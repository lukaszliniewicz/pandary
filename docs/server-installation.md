# Installing Pandary Server

There are two ways to run the server. Both use the same images and keep everything on
your machine.

| | [Installer](#the-installer) | [Docker Compose](#docker-compose-behind-your-own-proxy) |
|---|---|---|
| For | A machine where ports 80 and 443 are free | A machine that already runs a reverse proxy |
| Address | `https://pandary.local` at home, or your own domain | Your own domain, with your proxy's certificate |
| Certificate | Made for you | Yours |
| Backups | `sudo pandaryctl backup`, restore-tested; one before every upgrade | [`backup.sh`](#back-up-and-restore), which you schedule |
| Android app at home without a domain | Yes, it pairs with the server's own certificate | No, it needs a public certificate |

If neither point about proxies means anything to you, take the installer.

## What you need

- A 64-bit Intel or AMD machine (x86_64) with Linux, or Windows 11 with
  [WSL2](#windows-11). There are no ARM images yet, so a Raspberry Pi won't do.
- [Docker Engine](https://docs.docker.com/engine/install/) with the Compose v2 plugin.
- For the installer also `curl`, `openssl`, `tar` and Python 3.11 or newer. Current
  Debian, Ubuntu and Fedora have them or can install them; `install.sh` says what is
  missing.

| | Minimum | Comfortable |
|---|---|---|
| CPU | 2 cores | 4 cores |
| Memory | 4 GB | 8 GB |
| Disk, before your own files and backups | 20 GB | 40 GB on an SSD |

These are estimates from my own server with about 390 records and 1,800 files, previews
included. There, all containers together use about 1 GB of memory when idle, the images
2.5 GB of disk, the database 2 GB and the media 4 GB. A backup is a full copy, so leave
room for a few. Models that run on the same machine need their own memory on top; see
[Model providers](model-providers.md).

Pandary works without any AI model. You can add one later.

## The installer

```sh
curl -fLO https://github.com/lukaszliniewicz/pandary/releases/latest/download/install.sh
sudo bash install.sh
```

It downloads the latest release, checks that this project's release workflow signed it,
installs it under `/opt/pandary`, `/etc/pandary` and `/var/lib/pandary`, and starts it.
Read the script first if you like; it is short. `bash install.sh --help` lists its
options.

### At home

Without options the address is `https://pandary.local`. Phones and computers on the same
network find that name by multicast DNS. Guest networks, VPNs and some routers block it;
then give your router a fixed address for the server and install with it:

```sh
sudo bash install.sh --address 192.168.1.20
```

The server makes its own certificate, which your browser does not know. The first visit
therefore shows a warning. The page `/help` on your server has the certificate to
download and explains how to trust it. Compare the fingerprint with the one the installer
printed before you do.

### With your own domain

Point the domain at the machine, open ports 80 and 443 to the Internet, and:

```sh
sudo bash install.sh --domain pandary.example.org
```

The certificate comes from Let's Encrypt. If nginx, CloudPanel or another web server on
the same machine already uses those ports, either take
[Docker Compose](#docker-compose-behind-your-own-proxy), or keep `pandaryctl` with
`--behind-proxy` as described in
[Server operations](server-operations.md#behind-your-own-web-server).

Choose the address with some care. There is no way yet to change it on an installed server.

## Docker Compose behind your own proxy

```sh
mkdir pandary && cd pandary
curl -fLO https://github.com/lukaszliniewicz/pandary/releases/latest/download/compose.yaml
echo "PANDARY_ORIGIN=https://pandary.example.org" > .env
docker compose up -d
docker compose logs migrate
```

The last command shows the code for creating the owner account.

Pandary now listens on `127.0.0.1:8080`. Point your proxy there. It has to allow large
uploads and pass on the visitor's address, which the limits on sign-in attempts rely on.
With Caddy, this is all:

```caddyfile
pandary.example.org {
	reverse_proxy 127.0.0.1:8080
}
```

With nginx:

```nginx
client_max_body_size 256m;

location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto https;
    proxy_request_buffering off;
    proxy_read_timeout 120s;
}
```

A proxy in a container or on another machine cannot reach `127.0.0.1`. Give Pandary the one
address that the proxy can reach, in `.env`:

```sh
PANDARY_BIND=172.17.0.1:8080          # a proxy in a container on this machine
PANDARY_BIND=192.168.1.20:8080        # or this machine's own address, for a proxy elsewhere
PANDARY_TRUSTED_PROXIES=192.168.1.5   # then also the proxy's address
```

Don't use `0.0.0.0` on a machine that the Internet can reach. Docker opens published ports
past `ufw`, so a firewall rule would not close it. The last line makes Pandary believe only
your proxy about who is asking, so that nobody else on the network can get around the limits
on sign-in attempts.

Nothing else has to be configured: the first start creates the database password and the
keys in a volume called `secrets`.

### Back up and restore

Download `backup.sh` into the same folder:

```sh
curl -fLO https://github.com/lukaszliniewicz/pandary/releases/latest/download/backup.sh
sudo bash backup.sh
```

It stops Pandary while it copies the database, your files and the keys into a new folder
under `backup/`, and starts it again. To run it every night at three, add this line with
`sudo crontab -e`, with your folder:

```text
0 3 * * * bash /path/to/pandary/backup.sh
```

Copy the folders to another machine too, and delete the ones that you no longer need; the
script keeps them all. A backup contains the keys that open saved passwords, so keep it
private.

```sh
sudo bash backup.sh restore backup/2026-12-24-203000
```

This deletes what the installation holds and puts the backup back, with the version of
Pandary that made it. Records that you deleted for good after the backup are back, and have
to be deleted again.

On a new machine, make an empty folder with `backup.sh` in it, copy the backup's folder to
`backup/` inside that, and run the same command there.

### Upgrade

```sh
sudo bash backup.sh
curl -fLO https://github.com/lukaszliniewicz/pandary/releases/latest/download/compose.yaml
docker compose down
docker compose up -d
```

The database is updated on the way up. An older version cannot read a newer database, so
going back means restoring the backup.

## First sign-in

Open `/setup` on your server and enter the setup code. It works once and for 24 hours.

| | The code | A new one, when it has run out |
|---|---|---|
| Installer | `sudo cat /etc/pandary/onboarding-receipt` | `sudo pandaryctl bootstrap-reissue` |
| Compose | `docker compose logs migrate` | `docker compose up -d && docker compose restart api` |

That account is the owner. Add other people under **Settings → People & access**.

### Connect a phone

Install the [Android app](../README.md#android-app), then open **Account → Connect a
phone** in the browser and scan the code. With a home address, the app shows the
certificate's fingerprint first: compare it with the one on the server's `/help` page.

### Set up a model, if you want one

Add a provider under **Settings → Models**, test it, and choose what it may do under
**Settings → Processing** and **Settings → Search**. [Model
providers](model-providers.md) covers hosted and local ones and
[Provider guardrails](provider-guardrails.md) covers spending limits. An assistant of your
own can also do the work [over MCP](mcp.md). Nothing is sent to anybody before you set
this up, and things you added earlier can be processed afterwards.

## Looking after an installed server

These commands belong to the installer:

| | |
|---|---|
| Upgrade | Download `install.sh` again and run `sudo bash install.sh` |
| Check that all is well | `sudo pandaryctl doctor` |
| Back up | `sudo pandaryctl backup` |
| Start again after a crash or an interrupted installation | `sudo pandaryctl repair` |
| See what the server says | `sudo pandaryctl logs api worker` |
| Stop, and keep all data | `sudo pandaryctl uninstall` |

An upgrade makes a full backup first and puts it back if anything goes wrong. Backups are
in `/var/backups/pandary`; copy them to another machine, and delete old ones yourself.
[Server operations](server-operations.md) covers restoring, keys, mail, sign-in
protection and removing everything.

## Windows 11

Install [Docker Desktop](https://docs.docker.com/desktop/features/wsl/) with its WSL2
backend and an Ubuntu distribution, and turn on integration for that distribution in
Docker's settings. Don't install a second Docker inside it. Then run the installer in the
Ubuntu terminal, with an address that the rest of your network can use for the PC:

```sh
curl -fLO https://github.com/lukaszliniewicz/pandary/releases/latest/download/install.sh
sudo bash install.sh --address 192.168.1.20
```

Give the PC that address permanently in your router, and allow ports 80 and 443 through
the Windows and Hyper-V firewalls. The name `pandary.local` does not work here, because
multicast DNS does not leave WSL.

## When something doesn't work

- **`install.sh` says that a port is in use.** Another web server runs on this machine.
  See [the choice at the top](#installing-pandary-server).
- **It works on the server but not from a phone.** Check the firewall (ports 80 and 443,
  and UDP 5353 for `pandary.local`), and whether the phone is on the same network and not
  on the guest one. On Fedora:

  ```sh
  sudo firewall-cmd --permanent --add-service=http --add-service=https --add-service=mdns
  sudo firewall-cmd --reload
  ```

- **`pandary.local` is not found.** Some networks block multicast DNS. Add the name to your
  router's DNS or to the computer's hosts file, pointing at the server's IP address.
- **The address is wrong, and there is nothing in Pandary yet.** Remove the installation as
  described in [Server operations](server-operations.md#where-things-are-and-removing-them),
  then run `install.sh` with the right one.
- **An installation or an upgrade was interrupted.** Run `install.sh` again; it goes on with
  the address it was given. Once it says that Pandary is installed, use
  `sudo pandaryctl repair`.
- **The signature check fails.** Nothing was installed. Download `install.sh` again; if it
  still fails, please [open an issue](https://github.com/lukaszliniewicz/pandary/issues).
