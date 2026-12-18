# CampusHub

One portal with three things our university portal is missing:
**Lost & Found** · **Exam Seat Allocator** · **Course Notes Hub**, for students, lecturers and admins.

Runs on your laptop with no AWS at all (SQLite, files in `local_storage/`, emails printed in the terminal).
The same code runs on AWS (RDS MySQL, S3, SNS) by setting a few environment variables.

---

## 1. Run it on your laptop (5 minutes)

Needs Python 3.10+. In a terminal inside this folder:

```bash
# Windows
python -m venv .venv
.venv\Scripts\activate
pip install flask pymysql boto3

# macOS / Linux: same, but activate with  source .venv/bin/activate

python seed.py        # creates the database, demo accounts, halls and sample CSVs
python app.py         # open http://localhost:5000
```

`gunicorn` in requirements.txt is for the AWS servers only; you don't need it on Windows.

### Demo accounts (password for all: `pass1234`)

| Email | Role | Notes |
|---|---|---|
| admin@campushub.test | admin | manages halls, roles, lecturer courses |
| lecturer@campushub.test | lecturer | teaches CC401 and CC402 |
| sara@campushub.test | student | student no. 20230001 |
| omar@campushub.test | student | student no. 20230002 |
| mona@campushub.test | student | student no. 20230003 |

### Try every feature

1. **Lost & Found:** log in as Sara, post a *lost* "Black Casio calculator" in Library / Electronics.
   Log in as Omar, post a *found* "Casio calculator" in the same place → "1 possible match", both get an email (printed in the terminal).
2. **Exam seats:** log in as the lecturer → Exams → New exam (CC401) → upload `sample_data/students_130.csv` → Allocate.
   You get *"Need 10 more seats. Nothing was saved."* Log in as admin → Admin → Exam halls → add "Hall C" with 40 seats.
   Back as lecturer → Allocate → all 130 seated, one email each. Log in as Sara → My Seats.
3. **Course notes:** lecturer uploads a PDF to CC401 → published at once. Omar uploads one → goes to Approvals.
   Omar follows CC401. Lecturer approves → it appears, and followers get an alert. Nobody can upvote their own file.
4. **Admin:** the admin gets their own Overview page (stats, every admin tool, a "needs your attention" list) and menu:
   Users & roles (promote/demote, assign courses, student numbers), Exam halls, All exams, Note approvals,
   and moderation of course notes and Lost & Found. Promoting a student to lecturer or admin removes their student number.

Start fresh any time (stop the app first with Ctrl+C):

```bash
python seed.py --reset
```

### Automatic test

```bash
python tests/smoke_test.py     # 36 checks across every role and module
```

---

## 2. Project structure (who owns what)

| File | What it is | Owner |
|---|---|---|
| `app.py` | Starts the app, home page, `/health` (load balancer), `/stress` (scaling demo) | Member 2 |
| `config.py` | All settings from environment variables / `.env` | Member 2 |
| `db.py`, `schema.sql` | Database layer (SQLite locally, MySQL on RDS) and the tables | Member 2 |
| `aws.py` | S3 uploads and presigned links, SNS emails (with local fallback) | Member 2 |
| `auth.py` | Sign-up, login, roles (`login_required`, `role_required`) | Member 2 |
| `exams.py` | Exam seating: CSV upload, all-or-nothing allocation, clash check, hall lists | Member 2 |
| `lostfound.py` | Lost & Found posts and the matching rule | Member 3 |
| `notes.py` | Notes upload, approval, follow, upvote, download | Member 3 |
| `admin.py` | Halls, roles, lecturer courses | Member 3 |
| `templates/` | All pages (Bootstrap 5) | Member 3 |
| `lambda/lambda_function.py` | Lambda: new file in `notes/` → SNS email to course followers | Member 1 |
| `deploy/user_data.sh` | EC2 / Launch Template startup script | Member 1 |
| `seed.py`, `sample_data/` | Demo data for the video | Member 4 |

**Roles vs IAM:** student / lecturer / admin are app roles stored in the `users` table and checked on every page.
IAM is only used so the EC2 servers (LabInstanceProfile) and the Lambda (LabRole) can use S3 and SNS.

---

## 3. Deploy to AWS (Learner Lab, us-east-1)

Follow section 7 of the project plan PDF. Differences from the plan:

- **One SNS topic only: `campushub-alerts`.** Each user gets one email subscription when they sign up.
  The app keeps its filter policy up to date: personal alerts (match found, your seat) are sent with a
  `recipient` attribute; course alerts from the Lambda carry a `course` attribute and reach followers.
  A user must click the AWS confirm email once before anything arrives.
- **`SECRET_KEY` must be the same on every server**, or users get logged out when the load balancer switches servers.
- **Push this folder to GitHub first.** The user-data script clones it.

Steps in short:

1. RDS MySQL (db.t3.micro, 20 GB, Enhanced Monitoring **off**, database name `campushub`), S3 bucket, SNS topic `campushub-alerts`.
2. Fill in the `<...>` values in `deploy/user_data.sh`. Launch one t3.micro with **LabInstanceProfile** and that user data.
3. SSH / EC2 Instance Connect into it once and run the seed:
   `cd /opt/app && sudo python3 seed.py`
4. Open `http://<public-ip>`. Then build the Launch Template, Target Group (health check `/health`), ALB and Auto Scaling group (2–4).
5. Lambda: Python 3.12, role **LabRole**, paste `lambda/lambda_function.py`, env var `ALERTS_ARN`, S3 trigger on prefix `notes/`.
6. Load test from CloudShell: `ab -n 2000 -c 50 http://<alb-dns>/stress` and watch instances go from 2 to 3+.

Server logs: `sudo journalctl -u campushub -n 50`

The footer of every page shows which server answered (`served by ip-172-31-...`). Refresh in the video to show the load balancer switching servers.
