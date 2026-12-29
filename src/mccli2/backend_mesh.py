import asyncio

from meshcore import EventType

from .backend_companion import set_auto_fetch
from .helpers.errors import CmdError, ERR_DEVICE, ERR_NO_REPLY

MIN_REPLY_WAIT = 5  # seconds; the node's suggested timeout is used when it is longer

def node_name(mc, prefix):
    contact = mc.get_contact_by_key_prefix(prefix) if prefix else None
    return contact["adv_name"] if contact else prefix

def login_listener(mc, emit):
    """The callback for the answers to logins of companion `mc`, however late they come."""
    def on_answer(event):   # not a coroutine: it runs before the command waiting for the answer resumes
        prefix = event.payload.get("pubkey_prefix")
        ok = event.type == EventType.LOGIN_SUCCESS
        if getattr(mc, "login_pending", None) == prefix:
            mc.login_pending = None
        if prefix is not None and getattr(mc, "login_waiting", None) == prefix:   # the command reports it
            if not ok:
                mc.login_refused = prefix
            return
        emit({"event": "login", "node": node_name(mc, prefix), "ok": ok, "is_admin": bool(event.payload.get("is_admin"))})
    return on_answer

class MeshLink:

    def __init__(self, mc, contact, gateway):
        self.mc, self.contact, self.gateway = mc, contact, gateway  # gateway: name of the companion connection
        self.prefix = contact["public_key"][:12]

    def has_path(self):
        contact = self.mc.get_contact_by_key_prefix(self.prefix) or self.contact
        return contact.get("out_path_len", -1) >= 0

    async def login(self, password="", timeout=0): # default password is empty
        name = self.contact['adv_name']
        await self.mc.commands.reset_path(self.contact)
        # the companion keeps one login pending; login_listener leaves the answer to the one waiting for it
        self.mc.login_pending = self.mc.login_waiting = self.prefix
        self.mc.login_refused = None
        try:
            res = await self.mc.commands.send_login_sync(self.contact, password, timeout=timeout)
        finally:
            self.mc.login_waiting = None
        if self.mc.login_refused == self.prefix or res is not None and res.type != EventType.LOGIN_SUCCESS:
            raise CmdError(f"login to {name} refused", ERR_DEVICE)
        if res is None:
            raise CmdError(f"login to {name} failed (no answer yet)", ERR_NO_REPLY)

    async def send_login(self, password=""):
        """Sends a login without waiting: login_listener tells the answer. Returns the name of the node
        whose login was still pending, and is now forgotten by the companion, else None."""
        previous = getattr(self.mc, "login_pending", None)
        await self.mc.commands.reset_path(self.contact)
        self.mc.login_pending = self.prefix   # before sending, so a fast answer clears it
        res = await self.mc.commands.send_login(self.contact, password)
        if res is None or res.type == EventType.ERROR:
            self.mc.login_pending = None
            raise CmdError(f"could not send the login to {self.contact['adv_name']}",
                           ERR_DEVICE if res else ERR_NO_REPLY)
        if not isinstance(previous, str) or previous == self.prefix:
            return None
        return node_name(self.mc, previous)

    async def cmd(self, text):
        """CLI text to the node; returns its reply."""
        waiting = asyncio.create_task(self.mc.wait_for_event(
            EventType.CONTACT_MSG_RECV,
            attribute_filters={"pubkey_prefix": self.prefix, "txt_type": 1},
            timeout=60))  # listening before sending, so a fast reply is not missed
        was_fetching = None
        try:
            was_fetching = await set_auto_fetch(self.mc, True)   # the reply is a message: it has to be fetched
            sent = await self.mc.commands.send_cmd(self.contact, text)
            if sent is None or sent.type == EventType.ERROR:
                raise CmdError(f"could not send: {sent.payload if sent else 'no answer'}",
                               ERR_DEVICE if sent else ERR_NO_REPLY)
            wait = max(sent.payload.get("suggested_timeout", 0) / 800, MIN_REPLY_WAIT)
            reply = await asyncio.wait_for(waiting, wait)
        except asyncio.TimeoutError:
            reply = None
        finally:
            waiting.cancel()
            if was_fetching is False:
                await set_auto_fetch(self.mc, False)
        if reply is None:
            raise CmdError(f"no reply from {self.contact['adv_name']} (is the companion in its ACL? try login)", ERR_NO_REPLY)
        return reply.payload["text"]

    async def status(self):
        return await self._request(self.mc.commands.req_status_sync)

    async def telemetry(self):
        return await self._request(self.mc.commands.req_telemetry_sync)

    async def _request(self, binary_request):
        res = await binary_request(self.contact)
        if res is None:
            raise CmdError(f"no answer from {self.contact['adv_name']} (is the companion in its ACL? try login)", ERR_NO_REPLY)
        return res

    async def disconnect(self):
        """Nothing to tear down: the login belongs to the companion, not to us."""