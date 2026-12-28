import asyncio

from meshcore import EventType

from .backend_companion import set_auto_fetch
from .helpers.errors import CmdError, ERR_DEVICE, ERR_NO_REPLY

MIN_REPLY_WAIT = 5  # seconds; the node's suggested timeout is used when it is longer

class MeshLink:

    def __init__(self, mc, contact, gateway):
        self.mc, self.contact, self.gateway = mc, contact, gateway  # gateway: name of the companion connection
        self.prefix = contact["public_key"][:12]

    def has_path(self):
        contact = self.mc.get_contact_by_key_prefix(self.prefix) or self.contact
        return contact.get("out_path_len", -1) >= 0

    async def login(self, password=""): # default password is empty
        await self.mc.commands.reset_path(self.contact)
        res = await self.mc.commands.send_login_sync(self.contact, password)
        if res is None:
            raise CmdError(f"login to {self.contact['adv_name']} failed (no answer)", ERR_NO_REPLY)
        if res.type != EventType.LOGIN_SUCCESS:
            raise CmdError(f"login to {self.contact['adv_name']} refused", ERR_DEVICE)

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