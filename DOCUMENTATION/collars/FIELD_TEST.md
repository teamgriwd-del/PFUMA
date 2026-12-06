# GA5067 collar: field test checklist

The code is tested against the PDF's own example frames, but some things can only be proved with a real collar.
Work through these in order and write the results at the bottom.

## You need
- One GA5067 collar, charged, with a working SIM (data on, APN known).
- Agriseen's BLE tool app on a phone, and the magnet.
- An admin login on PFUMA/INOTHO and a farmer login on a second phone.
- A deployed build. Collars cannot reach a laptop on the local network.

## 1. Provision (GRIWD staff, about 5 minutes)
1. Admin → Operations → Collars → enter the serial from the label and the SIM APN → **Register collar**.
2. Hold the magnet on the power mark for 5–10 s until the green light flashes. You then have 1 minute.
3. In the BLE tool app, send each line from the setup sheet (use **Copy all lines**).
4. The last command (`AT+CAT=TEST,11223344`) makes the collar send a test message.
   **Pass:** within 2 minutes, step 4 of the sheet turns green: "Connected to PFUMA". "What it sent" shows the request.
   - If nothing arrives, the collar may not accept `:8443` in the URL. Note this and tell Claude, who will add a
     port-443 route for `/api/iot/ga5067/*` only.
5. Print the QR sticker and stick it on the collar box.

## 2. Ground truth (send the results to Claude)
From "What it sent", copy the first 3 requests: method, headers and body hex.
They answer the open questions:
- Is the body raw binary, hex text or JSON?
- How is the secret key sent?
- Does the collar read our downlink replies? Check whether "settings waiting" drops to 0 after its next check-in.

## 3. Farmer setup, timed (a non-technical person, no help)
Start a stopwatch. The farmer scans the QR **or types the serial from the collar's label**, logs in, links the collar
to an animal, and draws the paddock on the map (search the farm's place name, zoom in, tap the corners).

## 3b. Farmer connects a collar GRIWD never set up (no QR, no admin)
With a second collar that is **not** registered: the farmer goes to Add a collar, types its serial, presses
**Connect it myself**, and follows the 5 steps with the magnet and the BLE app.
**Pass:** the guide turns "Connected to PFUMA" by itself, and the collar shows on their Live map.
**Pass:** done in under 10 minutes without asking anyone.
Note every point where they hesitated.

## 4. Walk test
1. Set the collar to **Demo (every 2 min)** in Settings and wait for "settings waiting" to clear.
2. Carry the collar inside the paddock for 10 minutes. **Pass:** the status is green "Inside" and there are no alerts.
3. Walk 50 m or more beyond the fence and note the time you crossed it. **Pass:** "has left" arrives on the farmer's
   phone. Record the delay: it should be about 2–3 readings, so roughly 4–8 min on Demo.
4. Walk back in. **Pass:** a "back inside" message, and no repeated breach alerts.
5. Walk along the fence line for 5 minutes. **Pass:** no alert (the 15 m buffer).

## 4b. Live tracking
1. Open **Collars → Live map**, tap the animal, then press **Track live (30 min)**.
   **Pass:** within one normal reporting interval, the collar starts sending every minute. Check that "Last update"
   keeps saying about a minute ago.
2. Walk 20 m in a straight line. **Pass:** the trail on the live map follows you, and "Last move" shows roughly the
   distance between updates.
3. While it's live, open the BLE window and send `AT+TPERIOD`. **Pass:** it shows three windows, with every minute
   for the next 30 minutes **in Zimbabwe time**. If the times are 2 hours off, the collar's windows use UTC: tell
   Claude, and the fix is one constant (`ZW_UTC_OFFSET_H`).
4. Switch off mobile data on the SIM (or take the collar out of coverage) before the 30 minutes end, and turn it back
   on an hour later. **Pass:** the trail shows it went back to its normal interval on its own at the end of the window,
   and "settings waiting" then clears.

## 5. Accuracy
Export the trail (Collars → the collar → its path) and compare it with the route you walked in Google Earth.
Note the typical error in metres.

## 6. Alarms
Remove the collar from its strap or neck if that triggers the removal alarm. **Pass:** one "removed" alert, not
repeated. If a different alert appears, record which, because the PDF contradicts itself on the alarm bits.

## 7. Battery
Put the collar on **Balanced (30 min)** and record the battery % daily for 2 weeks.
The PDF says about 1 year at 30 minutes.

## 8. Step count (before the "not moving" trial is trusted)
The "not moving" alert (Collars → Smart alerts, a trial, off by default) uses the collar's step count. The payload
PDF calls the step field in reports without GPS "reserved", so first prove what the collar really sends.
Record everything in **Admin → Collars → Steps** (download the CSV) and **What it sent**.

1. Over Bluetooth, send `AT+TIMEZONE` (expect 2), `AT+SRTIME` (the daily step reset, expect 00:00), `AT+SMASK`
   (expect 120), `AT+TPERIOD` and `AT+TMODE`. Write down the replies.
2. Send `AT+TSENSOR=SENSOR,ON`. The first number in `+SENSOR:` is the step count right now.
3. **Still:** leave the collar fitted on a still object (or a resting animal) for 1 hour. The step count should
   barely change, between `AT+TSENSOR=SENSOR,ON` readings and in the Steps log.
4. **Walk:** count about 80 steps, read the steps again, then about 200 more (past the 120 threshold, so a GPS
   fix should follow). Do the steps go up by roughly that much?
5. **Reports without GPS:** in the Steps log, do "No GPS (heartbeat)" rows show a real, growing count, or always 0?
   The badge at the top says which. If always 0, the alert relies on reports with GPS only.
6. **Reset:** look at the readings either side of the reset time (`AT+SRTIME`): the count should drop to near 0.
7. Only after 3-6 look right, turn the trial on for one farm and note every warning: was the animal really still?

## Results
| Step | Date | Pass/Fail | Notes (delay, error in metres, odd behaviour) |
|---|---|---|---|
| 1 Provision | | | |
| 2 Ground truth | | | |
| 3 Farmer setup | | | |
| 4 Walk test | | | |
| 4b Live tracking | | | |
| 5 Accuracy | | | |
| 6 Alarms | | | |
| 7 Battery | | | |
| 8 Step count | | | |
