Current rewrite of meshcore-cli into v2.

## Install

Simply install from the git repo using `pipx` issuing

```bash
pipx install git+https://github.com/fdlamotte/mccli2.git
```

Then (as versions won't change) you can update doing

```bash
pipx reinstall mccli2
```

## Using mccli2

There is not much implemented. Two frontends: interactive and json. 


## Configuration

The interactive mode uses `~/.config/mccli2` on Linux (`$XDG_CONFIG_HOME/mccli2` if set), `~/.mccli2` elsewhere.

- `history`: the lines typed. Those with a password or a pin are not written.
- `init`: a script run at startup, before the `-d` devices are connected. It is written as at the prompt,
  one line at a time; blank lines and lines starting with `#` are skipped.
  `-i FILE` (`--init FILE`) runs another script instead, `--no-init` runs none.

## Scopes of channels and contacts

`preset_scope name scope` (in `init`, say) gives a scope to the channel or contact of that name on the companions
connected afterwards; `channel_scope` and `contact_scope` change it on one companion. `to` applies it, and leaving
the chat returns to the scope chosen with `scope`, or else to the default scope of the device.