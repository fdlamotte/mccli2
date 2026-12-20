"""SerialLink: a repeater, room or sensor on a serial line, driven through its text CLI.

A command is a line ended by CR. The node echoes it, then answers with lines that start
with "  -> "; anything else it prints on its own (a log, with `log start`) is an event.
"""
import asyncio

import serial
import serial.tools.list_ports
import serial_asyncio_fast

from .helpers.errors import CmdError, ERR_CONNECT, ERR_DEVICE, ERR_NO_CONNECTION, ERR_NO_REPLY

SETTLE = 0.5  # seconds the line is given to settle after opening
REPLY_WAIT = 3  # seconds to wait for the first line of an answer
QUIET = 0.3  # seconds of silence that end an answer

def scan():
    """The serial ports of this machine, as {short name: {"address", "description"}}."""
    return {p.name: {"address": p.device, "description": p.description}
            for p in serial.tools.list_ports.comports()}

def open_error(port, e):
    """The CmdError for a port that could not be opened (or did not answer in time)."""
    if isinstance(e, PermissionError):
        return CmdError(f"permission denied on {port}: is your user in the dialout group?", ERR_CONNECT)
    return CmdError(f"cannot open {port}: {str(e) or type(e).__name__}", ERR_CONNECT)

def reply_text(line):
    """What follows the arrow of an answer line, without the space after it."""
    text = line.split("->", 1)[1] if "->" in line else line
    return text[1:] if text.startswith(" ") else text

class Reply:
    """The answer to a command that is being collected."""

    def __init__(self, echo):
        self.echo, self.lines = echo, []
        self.first, self.more = asyncio.Event(), asyncio.Event()

class SerialLink:
    """The CLI of a node (cmd), and the lines it prints by itself, emitted as events:
    {"event": "line", "text": ...}, and {"event": "closed", "text": ...} when the line is lost."""

    def __init__(self, port, reader, writer, emit):
        self.port, self.reader, self.writer, self.emit = port, reader, writer, emit
        self.waiting, self.muted, self.closed = None, True, False  # muted: until the line has settled
        self.task = asyncio.create_task(self._read())

    @classmethod
    async def open(cls, port, baud, emit):
        try:
            reader, writer = await serial_asyncio_fast.open_serial_connection(url=port, baudrate=baud)
        except (OSError, serial.SerialException) as e:
            raise open_error(port, e) from e
        link = cls(port, reader, writer, emit)
        await asyncio.sleep(SETTLE)  # what the line prints while it settles is dropped
        writer.write(b"\r")  # wakes the CLI up
        await asyncio.sleep(SETTLE / 2)
        link.muted = False
        return link

    async def _read(self):
        try:
            while raw := await self.reader.readline():
                self.feed(raw.decode(errors="ignore").rstrip("\r\n"))
        except Exception:  # a broken line ends the reading, like a closed one
            pass
        self.closed = True
        self.emit({"event": "closed", "text": f"{self.port} closed"})

    def feed(self, line):
        if self.muted or not line.strip():
            return
        w = self.waiting
        if w is None:
            self.emit({"event": "line", "text": line})
        elif not w.first.is_set():
            if line.strip() == w.echo:  # the echo of our command
                return
            if line.startswith("  ->"):
                w.lines.append(reply_text(line))
                w.first.set()
            else:  # something the repeater printed on its own meanwhile
                self.emit({"event": "line", "text": line})
        else:  # more of the same answer
            w.lines.append(reply_text(line) if line.startswith("  ->") else line)
            w.more.set()

    async def cmd(self, text):
        """CLI text to the node; returns its reply (several lines are joined)."""
        if self.closed:
            raise CmdError(f"{self.port} is closed", ERR_NO_CONNECTION)
        w = self.waiting = Reply(text.strip())
        try:
            self.writer.write(f"{text}\r".encode())
            try:
                await asyncio.wait_for(w.first.wait(), REPLY_WAIT)
            except asyncio.TimeoutError:
                raise CmdError(f"no reply on {self.port}", ERR_NO_REPLY) from None
            while True:  # more lines of the answer, until the line has been quiet for a moment
                w.more.clear()
                try:
                    await asyncio.wait_for(w.more.wait(), QUIET)
                except asyncio.TimeoutError:
                    break
        finally:
            self.waiting = None
        reply = "\n".join(w.lines).rstrip()
        if reply.startswith(("Unknown command", "Error")):
            raise CmdError(reply, ERR_DEVICE)
        return reply

    async def disconnect(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.writer.close()