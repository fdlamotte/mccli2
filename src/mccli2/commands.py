from .kernel import command, CmdError

@command      
async def infos(mc):
    return await mc.commands.send_device_query()

@command
async def contacts(mc):
    await mc.ensure_contacts()
    return mc.contacts

@command
async def msg(mc, contact, text):
    await mc.ensure_contacts()
    contact = mc.get_contact_by_name(contact)
    if contact:
        return await mc.commands.send_msg(contact, text)
    raise CmdError(f"Unknown contact {contact}")