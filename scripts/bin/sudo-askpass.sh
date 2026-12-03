#!/bin/bash
# sudo's askpass helper. install.sh points sudo here when no terminal can take the password, as when an agent
# runs it, so Tyler types this Mac's password into a dialog instead.
exec osascript -e 'text returned of (display dialog "Dotfiles setup needs this Mac'"'"'s password for sudo." default answer "" with hidden answer with title "Dotfiles setup" with icon caution)'
