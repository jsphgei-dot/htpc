# Phone media test

Checks the phone's motion, microphone and both cameras end to end without a phone: a pretend phone sends known values
through the suite's Sunshine, and a 3DS program in a test Azahar writes down what a game sees. Use it when Moonlight
HTPC's camera, microphone or motion stops working, on Linux or Windows.

* `pretend_phone.c` pairs with Sunshine, starts a stream and sends what Moonlight HTPC sends, using the app's own
  `htpc_media.c`: accel 3, 4 and 5 m/s2, gyro 10, 20 and 30 degrees a second, a 440 Hz tone, a red front picture and a
  test pattern from the back camera. Build it with `build_phone.sh <moonlight-htpc checkout>`.
* `ctr/` is the 3DS program. Copy devkitPro's `examples/3ds/templates/application/Makefile` beside `source` and run
  `make` with devkitARM (`the Windows test PC` has devkitPro). It writes `phone-test.txt` to the emulated SD card every 2 seconds.
* `check.py` reads that file and prints PASS or FAIL for each source.
* `windows_setup.ps1` sets up a test Sunshine with its own settings, credentials and firewall rule, and a portable
  Azahar with the suite's phone settings, in `%LOCALAPPDATA%\htpc-phone-test`, so the owner's copies and saves stay
  untouched. It makes scheduled tasks that start them on the desktop and close the test Azahar.

## Steps

1. Start the test Sunshine, then `pretend-phone <PC address> <key folder> <PIN> <seconds> front.jpg back.jpg`.
2. The first time, enter the PIN through Sunshine's `/api/pin` with the test credentials while the pretend phone waits.
3. Start the test Azahar with `ctr.3dsx`, wait 20 seconds and run `check.py` on `user/sdmc/phone-test.txt`.
4. Close Azahar from the desktop session (the close task on Windows) as a background job with a timeout, and treat
   a close slower than 20 seconds as a hang.
5. Remove the firewall rule and the scheduled tasks, and delete the test folder.

Expected values: accel about 156, -208, 261 (512 a g), gyro about -10, -30, 20, a 440 Hz tone, the front camera red
and the back camera with detail. A flat grey picture means Azahar couldn't decode the JPEG, which Azahar's log shows
as "Couldn't read a picture from the phone".
