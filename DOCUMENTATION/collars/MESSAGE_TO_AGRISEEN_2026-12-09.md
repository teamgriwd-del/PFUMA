**Subject: GA5067 (GN1S067) cannot register on any network in Zimbabwe: "CAT Task [AT+CSQ?] error"**

Hello Gareth / Agriseen team,

We are integrating the GA5067 LTE collar into our livestock platform. Bluetooth setup, GPS and the stored
HTTPS settings all work, but the collar never connects to the mobile network. We would like to exchange this unit for the Cat1 version, and have a few questions.

**The collar**
- BLE name: GN1S067. Modem reported by the collar: MA510_GL LTE Module.
- `AT+NET` returns `+NET: CATM`.
- `AT+CAT=CFG` shows our HTTPS server URL, uplink/downlink paths and the APN, all stored correctly.

**What happens**
`AT+CAT=TEST,11223344` with `AT+LOG=ON` always stops at the signal check:

```
+LOG: DEBUG 69427348 CAT     TX, 11223344
+LOG: DEBUG 69434070 CAT     Task [AT+CGMM] pass
+LOG: DEBUG 69452521 CAT     Task [AT+CSQ?] error
+LOG: DEBUG 69452635 CAT     Task [AT+CGMM] pass
+LOG: DEBUG 69471084 CAT     Task [AT+CSQ?] error
+CAT: Send NG
```

The collar's own scheduled reports fail the same way (`TRACK Send NG`). They stay in the history queue.

**What we have ruled out**
- **Power:** same result at 2.95 V, 3.20 V and 3.56 V (`+SENSOR: …, 3.56, 100, …`).
- **SIM and operator:** same result with NetOne (APN internet.netone), Econet, and a new TelOne line (APN internet.telone),
  all tested in Harare. After the SIM change the collar restarted and fixed GPS, then failed at the same step.
- **The collar itself:** GPS fixes normally, Bluetooth and all AT configuration commands work.

**Our reading of the problem**
- The collar reports `+NET: CATM`, so we understand this unit is the **LTE-M (Cat-M1)** version. Your AT command document
  says `AT+NET` "can only query the network type and cannot configure it".
- Its modem is the MA510-GL. As we understand it, that module supports LTE-M and NB-IoT (possibly with 2G fallback), but
  not ordinary LTE Cat-1. So no setting on our side can turn this unit into the CAT1-EU version, because that's a
  different modem.
- We don't believe any Zimbabwean operator (NetOne, Econet, TelOne) offers LTE-M at present, while ordinary 4G and 2G
  coverage is good. That would explain why the modem never finds a network.
- We've changed settings only with your documented commands (`AT+CAT=CFG`, `AT+TPERIOD`, `AT+TIMEZONE`). Standard
  read-only modem queries such as `AT+COPS?` and `AT+CEREG?` are rejected by the collar with `+AT: ERROR(-10)`, so we
  can't see the modem's own network status.

**Our request: we'd prefer the CAT1-EU version**
1. Please **exchange this unit for the GA5067 LTE Cat1 (CAT1-EU) version**, and quote for the exchange and for future
   units. Please confirm its LTE bands, so we can check them against NetOne, Econet and TelOne before shipping.
2. Meanwhile, can the MA510-GL in this unit be switched to **2G (EGPRS) fallback or NB-IoT**, by a command or a firmware
   update? If so, please send the command or firmware and the update procedure, and we'll test it straight away.
3. What exactly does `CAT Task [AT+CSQ?] error` mean in your firmware: no network found, or a modem fault?
4. Please confirm whether this unit is the LTE-M version, as `+NET: CATM` suggests. We haven't seen it connect yet,
   and your document says the type is only known after a first successful communication.

Also: the unit came with a **CR34615 3.0 V** cell, but the user manual specifies an **ER34615 3.6 V** cell. At 3.0 V
the collar reports 0 % battery. Please confirm which cell is correct.

Full Bluetooth logs are available on request.

Thank you,
Arnold, GRIWD (PFUMA/INOTHO)
