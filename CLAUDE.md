# PFUMA/INOTHO — project rules for AI assistants

## Hardware: only the GA5067 collar and bought RFID tag scanners

**Scope change, 2026-12-04 (Arnold's decision):** PFUMA/INOTHO integrates one bought, off-the-shelf
device, the **Agriseen GA5067 GPS livestock collar (LTE)**, for paddock boundaries and breach alerts
(`backend/ga5067.py`, `backend/geofence.py`, `backend/collars.py`, `src/components/Collars/`). We don't
design or build hardware.

**Scope change, 2026-12-26 (Arnold's decision):** PFUMA/INOTHO also reads **RFID livestock ear tags** with
bought, off-the-shelf scanners, so a whole herd can be recorded at dipping, vaccination and similar jobs without
typing each animal. We only read tags. We don't design or build scanners or tags.

Everything else below still applies to all **other** hardware: no custom collars, no base stations,
no LoRa gateways, no sensors, no self-built ear-tag readers.

- **Never mention, describe, pitch, budget or document hardware or IoT** in anything you write
  about PFUMA: READMEs, platform docs, funding papers, pitch material, posters, slides,
  dissertation text, feature lists, roadmaps or "future work" sections.
- **Never add hardware** to the product, the roadmap or a budget unless the user explicitly asks
  for it in that conversation.
- Some old IoT code and design files are still in the repo (`hardware/`,
  `DOCUMENTATION/hardware/`, backend `/iot*` and `/admin/iot/*` routes, the web
  `HardwareSimulation` component and admin IoT tab, mobile `IoTScreen.js`, and the IoT database
  tables). They are **legacy and out of scope**: hidden from users and kept only because removing
  them hasn't been scheduled. Don't treat them as a feature, don't extend them, and don't use them
  as a source when describing the platform.
- `DOCUMENTATION/business-and-funding/BUDGET_PROPOSAL.md` is an old hardware budget. It is out of
  scope too; don't reuse any of it.

When describing what PFUMA does, use `DOCUMENTATION/platform/` and the live code (excluding the
legacy IoT parts above) as the source of truth.
