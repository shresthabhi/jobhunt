# 🚀 Server setup: from laptop to live site

> How jobhunt moved from a laptop to **[jobs.abhinav-shresth.com](https://jobs.abhinav-shresth.com)** on
> 2026-12-27: every command, where it was run, what it does, why we did it that way, and where we got stuck.

```mermaid
flowchart LR
    A["1 · Secure<br/>the server"] --> B["2 · Swap<br/>and Docker"] --> C["3 · Code<br/>and data"] --> D["4 · Build<br/>and start"] --> E["5 · Address<br/>and login"] --> F["6 · Turn on<br/>scraping"]
```

### ⚡ In a hurry?

| I want to… | Go to |
|---|---|
| 🔄 Put new code on the server | [Updating the server](#11-updating-the-server) |
| 🎛️ Stop, start or look at the app | [Everyday commands](#12-everyday-commands) |
| 🩺 Fix something that broke | [Troubleshooting](#13-troubleshooting) |
| 💾 Make a backup | [A manual backup](#a-manual-backup) |
| 📋 Know what is not done yet | [Still to do](#15-still-to-do) |

### 📖 Contents

| Setting up | Running it | Looking back |
|---|---|---|
| [1. What we built](#1-what-we-built) | [10. Turn on scraping](#10-turn-on-scraping) | [14. Where we got stuck](#14-where-we-got-stuck) |
| [2. Log in and secure the server](#2-log-in-and-secure-the-server) | [11. Updating the server](#11-updating-the-server) | [15. Still to do](#15-still-to-do) |
| [3. Swap and Docker](#3-swap-and-docker) | [12. Everyday commands](#12-everyday-commands) | |
| [4. Get the code onto the server](#4-get-the-code-onto-the-server) | [13. Troubleshooting](#13-troubleshooting) | |
| [5. Move the data](#5-move-the-data) | | |
| [6. The Docker setup, explained](#6-the-docker-setup-explained) | | |
| [7. Build and start](#7-build-and-start) | | |
| [8. Open it before it has an address](#8-open-it-before-it-has-an-address) | | |
| [9. The address and the login](#9-the-address-and-the-login-cloudflare) | | |

### 🧭 Where each command runs

Every command block has a label above it:

| Label | Where that is | The prompt looks like |
|---|---|---|
| 💻 **On your Mac** | Terminal on the laptop | `➜  ~` |
| 🖥️ **On the server** | After `ssh jobhunt` | `abhinav@srv…:~$`, or `root@srv…:~#` on the first day |
| 🌐 **In the browser** | The Cloudflare, GitHub or Hostinger website | |

> [!NOTE]
> `SERVER_IP` stands for the server's address. It is in Hostinger's dashboard and in `~/.ssh/config` on
> the Mac. Passwords, tokens and keys never belong in this file.

---

## 1. What we built

```mermaid
flowchart TD
    U["👤 You or your partner"] -->|"https://jobs.abhinav-shresth.com"| CF
    CF["☁️ <b>Cloudflare Access</b><br/>login by email code,<br/>only listed emails get past"] -->|"tunnel, opened from<br/>the server outwards"| CD
    subgraph S["🖥️ Server: Hostinger KVM 2, Ubuntu 26.04"]
        CD["<b>cloudflared</b>"] -->|"127.0.0.1:5180"| FE
        subgraph D["🐳 Docker"]
            FE["<b>frontend</b><br/>nginx: the built pages"] -->|"/api"| BE["<b>backend</b><br/>API, scheduler, scrapes, Chromium"]
        end
        BE <--> DATA[("<b>~/jobhunt/data</b><br/>database, resumes, attachments, cache")]
    end
    BE -->|"reads job pages"| WEB(["🌍 Company career sites"])
```

| Decision | Why |
|---|---|
| Hostinger KVM 2 (2 CPUs, 8 GB memory, about 96 GB disk) | Enough for the scraper, Chromium and a few users. Paid monthly, because we didn't know yet whether sites would block a server |
| Ubuntu 26.04, plain, no control panel | Long support, and a panel only uses memory. The app runs in Docker, so Ubuntu mostly just runs Docker |
| Docker | The same setup can be rebuilt anywhere, and Docker restarts the app after a crash |
| SQLite, not Postgres | One machine writes to the database. Moving needs real work (search and the change feed), see [Database design](database-design.md) |
| Stop the laptop, then copy once | Two running schedulers would scrape everything twice and leave two different databases |
| Cloudflare Tunnel + Access | The app has no login of its own. This adds one without code and without opening ports |

---

## 2. Log in and secure the server

A new server is attacked by automated password guessing within minutes. The goal of this part: only
someone holding our key file can log in, and only one port is open.

### First login and updates

💻 **On your Mac**

```bash
ssh root@SERVER_IP
```

The first connection shows the server's **fingerprint** and asks whether to trust it. To be sure it
is really our server, compare it with this, run in Hostinger's browser terminal:

🖥️ **On the server**, in Hostinger's browser terminal

```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

🖥️ **On the server**, as `root`

```bash
apt update && apt upgrade -y   # refresh the list of packages, then install all updates
reboot                         # start using the new system files
```

`&&` means "only continue if the previous command worked". It is used everywhere below.

### A normal user instead of root

🖥️ **On the server**, as `root`

```bash
adduser abhinav                # create the user and its password
usermod -aG sudo abhinav       # -aG: add to a group. The sudo group may run admin commands
```

**Why:** root can break anything without being asked. A normal user has to type `sudo`, and a
password, for each admin command.

### Log in with a key instead of a password

💻 **On your Mac**

```bash
ssh-keygen -t ed25519 -f ~/.ssh/jobhunt_vps -C "jobhunt-vps"
ssh-copy-id -i ~/.ssh/jobhunt_vps.pub abhinav@SERVER_IP
```

| Part | Meaning |
|---|---|
| `-t ed25519` | The type of key: modern and short |
| `-f …/jobhunt_vps` | A new file, so the existing key for another server is left alone |
| `-C` | A label, to recognise the key later |
| `ssh-copy-id` | Adds the **public** half (`.pub`) to the server. The private half never leaves the Mac |

The key has a **passphrase**: without it, a stolen key file is useless.

A shortcut in `~/.ssh/config` on the Mac, so `ssh jobhunt` is enough:

```
Host jobhunt
  HostName SERVER_IP
  User abhinav
  IdentityFile ~/.ssh/jobhunt_vps
  IdentitiesOnly yes
  AddKeysToAgent no
  UseKeychain no
```

The last two lines make the Mac ask for the passphrase every time. With `yes`, macOS remembers it, and
then every program running on the Mac can log in to the server without asking.

### Turn off password login

Only after `ssh jobhunt` worked with the key, and with the root window still open as a way back:

🖥️ **On the server**, as `abhinav`

```bash
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' | sudo tee /etc/ssh/sshd_config.d/00-jobhunt.conf
sudo sshd -t && sudo systemctl reload ssh
sudo sshd -T | grep -E '^(passwordauthentication|kbdinteractiveauthentication|permitrootlogin)'
```

| Part | Meaning |
|---|---|
| `sudo tee FILE` | Writes the text to a file as admin, and also prints it. A plain `>` would write without admin rights and fail |
| `00-` in the name | SSH uses the first value it finds, and files are read in name order. This one must come before `50-cloud-init.conf` |
| `sshd -t` | Checks the settings for mistakes. The reload happens only if they are valid |
| `sshd -T` | Shows the settings really in use. All three must say `no` |

### The firewall

🖥️ **On the server**, as `abhinav`

```bash
sudo apt install -y ufw && sudo ufw allow OpenSSH && sudo ufw enable
sudo ufw status verbose
```

> [!WARNING]
> **The order matters.** Allow SSH first, then switch the firewall on. The other way round locks you out.

---

## 3. Swap and Docker

### Swap

Swap is disk space used as overflow when memory is full. Without it, Linux kills a program, which
could be the scraper. It is a safety net for short peaks, not extra memory.

🖥️ **On the server**, as `abhinav`

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile && echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

Reserve a 2 GB file, let only root read it, format it as swap, start using it, and remember it after a
reboot (`/etc/fstab`). Run it once: `tee -a` adds a line every time.

### Docker

🖥️ **On the server**, as `abhinav`

```bash
sudo apt install -y ca-certificates curl && sudo install -m 0755 -d /etc/apt/keyrings && sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc && sudo chmod a+r /etc/apt/keyrings/docker.asc

echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" | sudo tee /etc/apt/sources.list.d/docker.list

sudo apt update && sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

sudo docker run --rm hello-world   # test: prints "Hello from Docker!"
```

The first command fetches Docker's signing key, the second adds Docker's own package source (checked
against that key), and the third installs it. **Why not Ubuntu's own package:** Docker's source is
the one its documentation supports, and it gets updates sooner.

---

## 4. Get the code onto the server

The server gets its own **deploy key**: it can read this one repository and nothing else on GitHub.

🖥️ **On the server**, as `abhinav`

```bash
ssh-keygen -t ed25519 -N "" -C "jobhunt-server"   # press Enter for the default location
cat ~/.ssh/id_ed25519.pub                          # copy this line to GitHub
ssh -T git@github.com                              # test
```

🌐 **In the browser, on GitHub:** repository → Settings → Deploy keys → Add, with **Allow write access unticked**. `-N ""`
means no passphrase, so `git pull` works without a person. That is acceptable because the key can
only read. Before answering `yes` to the first connection, compare the fingerprint with the one
GitHub publishes in its documentation.

🖥️ **On the server**, as `abhinav`

```bash
git clone git@github.com:shresthabhi/jobhunt.git ~/jobhunt
```

---

## 5. Move the data

### What was copied

About 2.9 GB of the 37 GB in `data/`:

| Copied | Size | Why |
|---|---|---|
| `jobhunt.db` | 2.4 GB | Nearly all the history: jobs, runs, resumes, matches |
| `embeddings.db` | 139 MB | Could be rebuilt, but that slows down the next match |
| `attachments/`, `resumes/` | 47 MB | Original files that can't be rebuilt |
| `scrape/live/`, `scrape/scrape.log` | 12 MB | Per-company progress of old runs |
| `scrape/workday_filters.json` | 24 KB | Workday filters already found to work |
| Hitachi's part of `cache/` | 334 MB | Its scrape timed out. A timeout discards everything collected, so the cached pages are the only progress left |

| Left on the laptop | Size | Why |
|---|---|---|
| The rest of `cache/` | 17 GB | Jobs that already have a description are skipped anyway |
| `jobs/` | 10 GB | Original files behind "Stored files". The text itself is in the database. Can be copied later |
| Old database backups | 6 GB | Not needed by the app |
| `scrape/host_cooldowns.json` | tiny | Waiting times that belonged to the laptop's connection |

### The commands

First stop the laptop app (Ctrl+C) and wait until no scrape is left:

💻 **On your Mac**

```bash
pgrep -fl jobhunt.scrape       # must print nothing
```

💻 **On your Mac**

```bash
scp ~/Projects/jobhunt/.env jobhunt:jobhunt/.env
caffeinate -i rsync -azP ~/Projects/jobhunt/data/jobhunt.db jobhunt:jobhunt/data/jobhunt.db
```

| Part | Meaning |
|---|---|
| `scp` | Copies one file over SSH. `.env` holds secrets, so it never goes through Git |
| `caffeinate -i` | Keeps the Mac awake until the copy is done |
| `rsync -a` | Keeps file dates. The cache needs them: they decide when a page is too old |
| `-z`, `-P` | Compress on the way; show progress and continue after an interruption |

The other files came from two lists (`--files-from`), so nothing extra was copied by accident.

**Check the copy.** The size must be the same on both sides:

💻 **On your Mac**

```bash
stat -f %z ~/Projects/jobhunt/data/jobhunt.db
```

🖥️ **On the server**, as `abhinav`

```bash
stat -c %s ~/jobhunt/data/jobhunt.db
```

> [!WARNING]
> Copying `jobhunt.db` directly is only safe while the app is **stopped**. While it runs, recent
> changes are in a second file (`jobhunt.db-wal`), and the copy could be incomplete. For a running
> app, use the [backup command](#a-manual-backup).

### Start with scraping off

🖥️ **On the server**, as `abhinav` · in `~/jobhunt`

```bash
cd ~/jobhunt && chmod 600 .env && sed -i 's/^JOBHUNT_SCHEDULER_ENABLED=.*/JOBHUNT_SCHEDULER_ENABLED=false/' .env && printf '\nJOBHUNT_AUTO_RESUME=false\n' >> .env
```

`chmod 600` lets only our user read the secrets. `sed -i` replaces one line in the file. `>>` adds to the
end of the file (a single `>` would erase it). The `\n` at the start is needed because the file did not
end with a line break, and the new setting would have been glued to the API key.

---

## 6. The Docker setup, explained

Docker builds an **image** (a packaged copy of the app and everything it needs) and runs it as a
**container**. [docker-compose.yml](../docker-compose.yml) describes our two containers.

| Setting | What it does | Why |
|---|---|---|
| `restart: unless-stopped` | Starts the container again after a crash or a reboot | Nobody has to notice at night. It stays stopped if you stopped it |
| `ports: ["127.0.0.1:5180:5180"]` | Reachable only from the server itself | **Docker's ports go around the firewall.** Without `127.0.0.1`, the app would be open to everyone even though ufw is on |
| `volumes: ./data:/app/data` | The container uses a folder on the server's disk | Containers are thrown away on every update. The data must not be |
| `shm_size: 1gb` | More shared memory | Chromium crashes on Docker's default of 64 MB |
| `init: true` | A small helper process | Cleans up after finished scrapes and Chromium |
| `TZ: America/New_York` | The container's clock | Containers use UTC, see [problem 5](#14-where-we-got-stuck) |
| `logging` | At most 50 MB of logs per container | Docker never deletes logs by itself |
| `env_file: .env` | Settings and secrets | Kept out of the image and out of Git |

**Backend image** ([backend/Dockerfile](../backend/Dockerfile)): Python 3.12, two system packages, the
Python packages, Chromium, then our code. The order is deliberate: Docker reuses finished steps until
the first one that changed. Code changes most often, so it comes last, and a normal update skips the
slow steps. On every start it updates the database structure (`alembic upgrade head`), loads the company
list, and starts the API.

**Frontend image** ([frontend/Dockerfile](../frontend/Dockerfile)): one stage builds the pages, and a
second, small one serves them with nginx. [nginx.conf](../frontend/nginx.conf) also passes `/api/…` to
the backend, so the browser only ever talks to one address.

---

## 7. Build and start

🖥️ **On the server**, as `abhinav` · in `~/jobhunt`

```bash
cd ~/jobhunt && sudo docker compose up -d --build
```

| Part | Meaning |
|---|---|
| `up` | Create and start the containers. Ones that did not change are left alone |
| `-d` | In the background, so you can close the terminal |
| `--build` | Build the images again first. Without it, Docker runs the **old** code |

Then check it:

🖥️ **On the server**, as `abhinav` · in `~/jobhunt`

```bash
sudo docker compose ps                                  # both must be "Up"
curl -s localhost:8000/health; echo                     # job and company counts
sudo ss -tlnp | grep -E ':(8000|5180)'                  # both must say 127.0.0.1, not 0.0.0.0
```

The counts matched the laptop exactly: 214,371 jobs and 1,632 companies.

---

## 8. Open it before it has an address

💻 **On your Mac**

```bash
ssh -N -L 5180:localhost:5180 jobhunt
```

`-L` connects port 5180 on the Mac to port 5180 on the server, inside the encrypted SSH connection.
`-N` means "only this connection, no command line". It prints nothing while it works. Open
`http://localhost:5180`, and press Ctrl+C to close it.

This still works, and it is the way in if Cloudflare ever has a problem.

---

## 9. The address and the login (Cloudflare)

> [!CAUTION]
> **The login rule comes first, then the address.** The other way round, the app would be open to everyone
> in between, including the buttons that start scrapes and the uploaded resumes.

🌐 **In the browser, on the Cloudflare dashboard**, except where a server label appears:

1. **Login method:** Zero Trust → Integrations → Identity providers → One-time PIN. Cloudflare emails
   a code to log in with.
2. **Login rule:** Zero Trust → Access controls → Applications → Self-hosted. Hostname
   `jobs.abhinav-shresth.com`, path empty. One policy: **Allow**, Include → **Emails**, listing each
   allowed address. Never "Everyone". The policy's session duration overrides the application's, so
   set it there.
3. **Tunnel:** Networking → Tunnels → Create, then install the connector on the server:

   🖥️ **On the server**, as `abhinav`

   ```bash
   curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg > /dev/null
   echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' | sudo tee /etc/apt/sources.list.d/cloudflared.list
   sudo apt update && sudo apt install -y cloudflared
   sudo cloudflared service install YOUR_TOKEN          # the token is a secret
   systemctl is-active cloudflared; systemctl is-enabled cloudflared
   ```

   `active` means it is running. `enabled` means it starts by itself after a reboot.
4. **Address:** open the tunnel → Routes → Add route → Published application. Service URL
   `http://127.0.0.1:5180`. Plain HTTP is fine here because it stays inside the server; visitors get HTTPS.

**Always check from outside, without logging in:**

💻 **On your Mac**

```bash
curl -sI https://jobs.abhinav-shresth.com/api/health | grep -iE '^(HTTP|location)'
```

| Answer | Meaning |
|---|---|
| `302` to a `cloudflareaccess.com` address | ✅ Private |
| `200` | ❌ Open to everyone. Delete the route at once |

**To give someone access,** add their email to the policy. jobhunt has no user accounts, so everyone who
gets in can do everything.

---

## 10. Turn on scraping

🖥️ **On the server**, as `abhinav` · in `~/jobhunt`

```bash
cd ~/jobhunt && sed -i -E 's/^(JOBHUNT_SCHEDULER_ENABLED|JOBHUNT_AUTO_RESUME)=.*/\1=true/' .env && sudo docker compose up -d
curl -s localhost:8000/scrape; echo        # "running":true while a scrape runs
```

The scheduler works from 09:00 to 18:00 New York time ([config.yaml](../config.yaml)). Each company is
scraped successfully once a day, so a quiet afternoon usually means the list is finished. See
[the planner](workflows/7-scrape-planner.md).

> [!TIP]
> `/schedule` shows what is **waiting**, and its `next_run_at` says "now" whenever something is.
> It does not prove that anything started. Use `/scrape` or the Live scrape page for that.

> [!IMPORTANT]
> **Keep the laptop's production app off.** Otherwise both scrape everything.

---

## 11. Updating the server

Development stays on the Mac, in `~/Projects/jobhunt-dev`. The server only ever runs `master`.

```mermaid
flowchart LR
    A["💻 Try it in<br/>jobhunt-dev"] --> B["💻 Merge into<br/>master"] --> C["💻 git push"] --> D["🖥️ git pull"] --> E["🖥️ docker compose<br/>up -d --build"] --> F["🌐 Check<br/>the site"]
```

🖥️ **On the server**, as `abhinav` · in `~/jobhunt`

```bash
cd ~/jobhunt && git pull && sudo docker compose up -d --build
```

| What changed | What to run on the server |
|---|---|
| Code, a Dockerfile, packages | The command above |
| `paused.yaml`, `overrides.yaml` | The command above: they are part of the image |
| Only `config.yaml` or `scoring.yaml` | `git pull && sudo docker compose restart backend`. They are not part of the image, and the container keeps seeing the old file until it restarts |
| `.env` | `sudo docker compose up -d`. A plain `restart` does **not** read `.env` again |
| The database structure | The command above; the new structure is applied at start. **[Back up](#a-manual-backup) first** |

**What happens during an update**

- The old version keeps running while the new one builds. Then there are about 30 seconds of errors
  while the backend is replaced.
- If the build **fails**, the old version simply stays up.
- A scrape in progress is stopped. With auto-resume on, it continues after a few minutes with the
  companies it had not finished. Updating after 18:00 New York time avoids this.
- `data/` is not touched.

> [!WARNING]
> **Never edit code on the server.** `git pull` refuses to overwrite changed files, and the change would be
> missing from GitHub.

### Going back to an earlier version

🖥️ **On the server**, as `abhinav` · in `~/jobhunt`

```bash
cd ~/jobhunt && git log --oneline -5
git checkout COMMIT && sudo docker compose up -d --build
```

Return with `git checkout master`. This is only safe if the versions in between did not change the
database structure. If they did, restore the backup from before the update as well.

### Clean up old builds

Every build leaves old layers on the disk:

🖥️ **On the server**, as `abhinav`

```bash
df -h /                          # how full is the disk?
sudo docker image prune          # delete images nothing uses any more
```

---

## 12. Everyday commands

Run on the server, in `~/jobhunt`:

| I want to… | Command |
|---|---|
| See if it runs | `sudo docker compose ps` |
| Read the logs (Ctrl+C to leave) | `sudo docker compose logs -f backend` |
| Read the scrape output | `tail -50 data/scrape/api_scrape.log` |
| Stop everything | `sudo docker compose stop` |
| Start it again | `sudo docker compose start` |
| Restart the backend | `sudo docker compose restart backend` |
| Scrape one company now | `sudo docker compose exec backend uv run python -m jobhunt.scrape --exact --company "NAME"` |
| The same, and close the window | Add `-d` after `exec` |
| Check the tunnel | `systemctl status cloudflared` |
| Check memory and disk | `free -h; df -h /` |

`exec` runs a command **inside** the running container, where Python and the app are installed.

### A manual backup

Safe while the app is running, because SQLite makes a consistent copy itself:

🖥️ **On the server**, as `abhinav` · in `~/jobhunt`

```bash
cd ~/jobhunt && sudo docker compose exec backend uv run python -c "import sqlite3; s=sqlite3.connect('/app/data/jobhunt.db'); d=sqlite3.connect('/app/data/jobhunt-backup.db'); s.backup(d); print(d.execute('pragma integrity_check').fetchone()[0])"
```

It should print `ok`. Then keep a copy somewhere other than the server:

💻 **On your Mac**

```bash
rsync -azP jobhunt:jobhunt/data/jobhunt-backup.db ~/jobhunt-backups/
```

### Does it come back by itself?

| What happens | Comes back? |
|---|---|
| The app crashes | ✅ Yes, Docker restarts it |
| The server reboots | ✅ It should: Docker, the containers and the tunnel are all set to start. **Not tested yet** |
| You stopped it | ⏸️ No, until you start it |
| The app hangs without crashing | ❌ No. Restart it |
| The disk is lost | ❌ No. Only a backup helps |

---

## 13. Troubleshooting

| You see | Likely cause | Do this |
|---|---|---|
| Cloudflare error 502 | The tunnel works, the app does not answer | `sudo docker compose ps`, then the logs |
| Cloudflare error 1033 or 530 | The tunnel is down | `sudo systemctl restart cloudflared` |
| No login code arrives | The email is not in the policy, or it is in spam | Check the policy for typos |
| The page opens, but shows errors | The backend is starting or has stopped | Wait 30 seconds, then read the logs |
| Build fails | The reason is in the lines **above** `ERROR` | Read those. The old version is still running |
| Nothing is being scraped | Finished for today, outside 09:00–18:00, or the scheduler is off | `curl -s localhost:8000/schedule` |
| Purple "Put off (site refusing)" | The site answered with bot checks. Not a fault in the app | Nothing. It tries again later |
| Many sites fail that used to work | They may be blocking the server | See the Scrape health page |
| `Permission denied (publickey)` | Wrong user or key | Use `ssh jobhunt`, not the bare address |
| Locked out completely | | Hostinger's browser terminal |

---

## 14. Where we got stuck

Five of these were faults in our own code or Docker setup. They stayed hidden because the Docker
setup had never been fully built, and the app had only ever run on one Mac.

| # | What we saw | The real cause | The fix |
|---|---|---|---|
| 1 | Build stopped at the Chromium step: `Expected a Python module at: jobhunt/__init__.py` | `uv run` also tries to install our app, whose code is copied in only two steps later | `uv run --no-sync` for that step (`234bec4`) |
| 2 | **The same step** failed again: `libatomic.so.1: cannot open shared object file` | Playwright brings its own Node, which needs a library the small Python image leaves out | Install `libatomic1` (`dee4d05`) |
| 3 | The site stayed blank through the SSH tunnel, while the server answered in milliseconds | The frontend ran in development mode: 6.9 MB in 42 uncompressed files | A production build served by nginx, about 0.15 MB (`add632c`) |
| 4 | `git pull` on the server would soon have been blocked | Every scrape rewrote `adapter_coverage.csv`, a file tracked by Git | Git ignores it now. It is only a report and can be rebuilt (`132781a`) |
| 5 | The scheduler was on, 35 companies were waiting, and nothing started | The first check was set to "now" without a timezone. The server's clock is UTC, the scheduler read it as New York time, and waited 5 hours. After every restart | Give the time its timezone, and run the container on New York time (`395d5fe`) |

Smaller ones:

| What we saw | Explanation |
|---|---|
| `cloudflared: command not found` | The dashboard's `service install` command connects the program but does not install it |
| `Permission denied` from `sshd -T` and `ufw status` | They need `sudo` |
| `authorized_keys` had 0 lines | No key was installed yet, so password login had to stay on until one was |
| Red text in Firefox's console | It came from a browser extension, not from jobhunt. A private window shows whether a message is ours |
| The live address was `jobs.`, not the planned `job.` | The login rule must match the real address exactly, so we checked the live one again |

### What we learned

1. **The same failing step is not the same error.** Problems 1 and 2 stopped at the same line for
   different reasons. Read the message, not the step.
2. **Test a build where it will run.** Two builds failed on the server before we ran the real one on the
   Mac first, for the server's processor type (`docker build --platform linux/amd64`).
3. **A server is not a laptop.** It has another clock, fewer system tools and a slower connection to you.
   Problems 2, 3 and 5 all came from that.
4. **"Enabled" is not "running".** Check the result (a scrape in progress), not the setting.
5. **Protect first, publish second.** True for SSH (key before passwords off), the firewall (allow before
   enable) and Cloudflare (login before address).

---

## 15. Still to do

| What | Why it matters |
|---|---|
| 🔴 **Nightly backups, stored off the server** | The server has the only up-to-date copy of the data. This is the biggest risk today |
| 🟠 **Delete old cache files** | `data/cache` reached 18 GB on the laptop and is never cleaned. It would slowly fill the disk |
| 🟠 **Watch Scrape health for the first days** | We skipped the blocking test. The laptop's success rate on 2026-12-27 was 98% |
| 🟠 **Finish Hitachi Energy India** | Run it by hand, then remove its line from `paused.yaml`. Its copied cache expires from 2026-12-29, about 06:40 New York time |
| 🟡 **Test a reboot** | `sudo reboot` in the evening, then check that the site comes back |
| 🟡 **A login inside the app** | Needed before more people use it, so that not everyone can start scrapes or read all resumes |
| ⚪ **Copy `data/jobs/`** (optional, 10 GB) | Brings back the "Stored files" of older jobs |
