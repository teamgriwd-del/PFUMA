# DVS workspace

Officers of the Department of Veterinary Services see a dashboard for their level. Every other vet keeps the normal vet dashboard.

| Level | Area | Main work |
|---|---|---|
| Field officer | The dip tanks assigned to them | Dip sessions (also without signal), sick animals, forms 001, 002 and 005 |
| District vet | One district | Acknowledge cases, validate forms, quarantine orders (form 009), movement permits |
| Provincial vet | One province | Compare districts, movement permits, orders, questions to districts |
| Chief Director | The country | National figures, movement rules, outbreak alerts, report |

## Where things are

- `backend/dvs.py`: tables (`dvs_*`, created when the backend starts), access rules and all `/dvs/*` routes.
- `src/components/DVS/`: the screens. `Home.jsx` is the overview, `Farms.jsx` the farm list and farm page, `lib.js` the API calls and the offline outbox.
- `backend/app.py`: signing or refusing a movement permit, witnessing a clearance, deciding an outbreak report and sending a broadcast all check the officer's posting.
- `backend/districts.py`: the checked list of Zimbabwe's districts, with sources. `backend/load_districts.py`: checks the real office table, and with `--load` adds what is missing. Demo and real offices never share records. DVS still has to confirm its own list. The list also names 27 more census places, mostly towns, so a road check doesn't treat Mutare Urban and Mutare Rural as one place. No DVS office is given for a town or a city yet.
- `backend/seed_dvs_demo.py`: demo data. `backend/tests/test_dvs.py`: tests.

## How access works

A row in `dvs_postings` links a verified vet to a unit (centre, district, province or head office) with start and end dates. The area, post, signing rank
and station always come from that row, never from what the person types. There is no admin screen for postings yet; the demo script creates them.
The account, the posting and its offices must all be demo or all be real. If not, or if an office is missing, the officer gets a message to have the posting finished. Office notifications use the same check (`staff_at`), so an officer who is shut out gets none. Once an officer has held a post, losing it closes every officer page, old and new, until they are posted again; they keep their own account, messages and the marketplace (`officers.without_post`). Vets who were never posted are not affected.
Real vets, posted or not, never see demo farmers on any page.

Demo postings, rules and orders only reach demo accounts (`users.avatar_seed = 'pfuma-demo-2026'`). Real farmers are never blocked or messaged by them.

## Run it on your computer

You need Python 3, Node.js and MariaDB (XAMPP has it). `schema.sql` does not load on a fresh MySQL 8.

```
git clone https://github.com/teamgriwd-del/PFUMA.git
cd PFUMA
npm install
cd backend
pip install -r requirements.txt
```

Create an empty database called `pfuma`, load `backend/schema.sql` into it, and set `PFUMA_DB_USER` and `PFUMA_DB_PASSWORD` if they aren't `root` and empty. Then, in `backend/`:

```
python seed_demo_data.py
python seed_dvs_demo.py
python app.py
```

In a second terminal, in the main folder: `npm run dev`. Logins are in `DOCUMENTATION/setup/DEMO_ACCOUNTS.md`.

## Tests

Copy the seeded database to one whose name ends in `_test`, then in `backend/`, with `PFUMA_DB_NAME` set to that copy: `python -m unittest tests.test_dvs`.
The tests change data, so they skip any other database.

## Still open

- To confirm with DVS: which diseases have the 24-hour deadline, the 7 days allowed for returns, who signs orders and permits, and the breeding rule.
- Not built: forms 003, 004, 006, 007, 008, 010 and 011, a screen for assigning postings, and these screens in the phone app.
