#!/bin/sh
# Run on the Pi as the pi user: installs deploy/podrec.service as a user unit that starts at boot.
# enable-linger is what lets a user unit run without a login; it may ask for the password once.
set -e
mkdir -p ~/.config/systemd/user
cp "$(dirname "$0")/podrec.service" ~/.config/systemd/user/podrec.service
systemctl --user daemon-reload
systemctl --user enable podrec.service
loginctl enable-linger "$USER"
systemctl --user restart podrec.service
systemctl --user --no-pager status podrec.service | head -5
