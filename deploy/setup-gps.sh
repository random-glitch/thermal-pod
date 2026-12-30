#!/bin/sh
# One-off Pi setup for a u-blox GPS on the UART with its PPS pad on GPIO18 (header pin 12).
# Run as root on the Pi, then reboot. Safe to run twice. Undo: delete the lines it added.
set -e
CFG=/boot/firmware/config.txt
CMD=/boot/firmware/cmdline.txt

grep -q '^enable_uart=1' $CFG || printf '\n# thermal-pod GPS\nenable_uart=1\n' >> $CFG
grep -q '^dtoverlay=pps-gpio' $CFG || printf 'dtoverlay=pps-gpio,gpiopin=18\n' >> $CFG

# the login console must not own the port the GPS talks on
sed -i -E 's/(^| )console=(serial0|ttyAMA0|ttyS0),[0-9]+//g; s/^ +//' $CMD
systemctl disable --now serial-getty@ttyS0.service serial-getty@ttyAMA0.service 2>/dev/null || true

# pi must be able to read the port and the pps node
usermod -aG dialout pi
echo "done; reboot, then: ls -l /dev/serial0 /dev/pps0 ; cat /dev/serial0 (needs the GPS wired)"
