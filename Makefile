# steam-bt-pad-off: make Steam's "Turn off controller" work for Bluetooth gamepads.
# Everything installs into the user's home. Nothing here needs root or a compiler.
# PREFIX, LIBDIR and UNITDIR are passed on to the scripts; their defaults are in paths.sh.

.PHONY: install uninstall test test-install reproduce

install:
	./install.sh

uninstall:
	./uninstall.sh

# No gamepad, Bluetooth or Steam needed.
test:
	python3 -B tests/test_pad_off.py

# install.sh and uninstall.sh, in a temporary home.
test-install:
	tests/install.sh

# Shows the bug on this computer: needs a Bluetooth gamepad and Steam running.
reproduce:
	python3 -B tests/reproduce.py
