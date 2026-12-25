<p align="center">
  <img src="assets/brand/pandary-logo.png" width="180" alt="Pandary panda logo" />
</p>

# Pandary

Pandary remembers what you own and where you put it. Take a photo, say what you know, and
move on. Later, find the thing by its name, by what it looks like, by the box it is in, or
by a vague idea of what it was for.

It runs on your own machine: a server with a web app, and an Android app that works
without a connection. A model can name and sort what you add, if you let it. Pandary is
just as usable without one.

> **This is an alpha.** I use it for my own things, but few other people have tried it
> yet. Keep backups, and don't make it the only place for records you cannot replace.

<p align="center">
  <img src="assets/screenshots/web-catalogue.jpg" width="820" alt="The catalogue in the web app: photos of things with their names and places" />
</p>
<p align="center">
  <img src="fastlane/metadata/android/en-US/images/phoneScreenshots/1.jpg" width="230" alt="The Android app: a search field, what is due, lent out and to buy, and a list of things" />
  <img src="fastlane/metadata/android/en-US/images/phoneScreenshots/2.jpg" width="230" alt="A record on the phone: a room temperature monitor and the two parts it is made of" />
  <img src="fastlane/metadata/android/en-US/images/phoneScreenshots/3.jpg" width="230" alt="Places on the phone: a flat with its rooms, a workbench and a drawer" />
</p>
<p align="center"><sub>A made-up household. Its photos are AI-generated.</sub></p>

## What it does

**Putting things in is quick.** Photos from several sides, a voice note, a few words, or
the barcode of a book. Nothing is required, not even a name, and nothing makes you wait:
unfinished records are fine and can be sorted out later. Letters, invoices and PDFs are
read into text you can search, next to the originals.

**Things are in places, and places are in places.** House, room, shelf, box, all the way
down. Print a label for a box, scan it with the phone, and see what is inside or put
something in. Things can also be [made of other
things](docs/catalogue-semantics.md#things-made-of-other-things), and the parts remember
where they came from.

**Finding works the way you remember.** Exact words, misspelt words, properties and
categories; and with a model for it, meaning ("something to measure with"), a description
of a photo, or a similar photo.

**It keeps track of the dull parts.** When the guarantee ends, [who borrowed
it](docs/catalogue-semantics.md#loans), what is [running
low](docs/catalogue-semantics.md#stock-and-the-shopping-list), what it cost and [what it
is all worth](docs/catalogue-semantics.md#totals-and-the-list-for-an-insurer) to an
insurer. [Reminders](docs/notifications.md) go to email, ntfy, Gotify or a webhook.

**Suggestions stay suggestions.** Whatever a model proposes is marked as such, shows what
it is based on, and waits for your yes. You can also [ask for
something](docs/catalogue-semantics.md#requests), for example "I built this from the ESP32
and the sensor in the blue box, put it in the living room", and approve the plan before
anything changes.

**More than one person can use it.** Accounts, separate workspaces, roles, and two-step
sign-in. You can show a single record to somebody without an account through a [link that
expires](docs/share-links.md).

**Your data can leave.** [CSV](docs/csv.md) in and out, and a [full
export](docs/export-format.md) with every photo.

The web and Android apps speak English and Polish. [Another
language](CONTRIBUTING.md#languages) is one text file per app.

## Install the server

You need a 64-bit Intel or AMD machine with Linux and Docker, about 4 GB of memory and
20 GB of disk. On a machine where ports 80 and 443 are free:

```sh
curl -fLO https://github.com/lukaszliniewicz/pandary/releases/latest/download/install.sh
sudo bash install.sh
```

Pandary is then at `https://pandary.local` on your home network. Add `--domain` for a
public address with a certificate from Let's Encrypt.

If you already have a reverse proxy, take the Compose file:

```sh
curl -fLO https://github.com/lukaszliniewicz/pandary/releases/latest/download/compose.yaml
echo "PANDARY_ORIGIN=https://pandary.example.org" > .env
docker compose up -d
docker compose logs migrate      # shows the code for creating your account
```

[Installing Pandary Server](docs/server-installation.md) explains both, with Windows,
backups, upgrades and what to do when something doesn't work.

## Android app

Download `pandary-VERSION.apk` from the [latest
release](https://github.com/lukaszliniewicz/pandary/releases/latest) and open it on a phone
or tablet with Android 11 or newer.
[Obtainium](https://github.com/ImranR98/Obtainium) can keep it up to date from the same
page. F-Droid takes apps after six months of public development, so I plan to [submit it in
June 2027](https://github.com/lukaszliniewicz/pandary/issues/6).

The app keeps your catalogue on the device, so you can look things up and add new ones in
a cellar without a signal; they are sent when the server is within reach again. Photos
that were taken on another device show while the server is within reach. On a tablet, lists
and what you open from them are side by side.

It also prints to a number of cheap Bluetooth label printers. I have confirmed the PD01,
V5G, D11 and D110; [others](docs/android-label-printing.md) should work, but I could not
try them.

## Models and your privacy

Your photos and texts stay on your server until you connect a provider and choose what it
may do. Then Pandary sends what that task needs, within the
[limits](docs/provider-guardrails.md) you set. OpenAI, Anthropic, Vertex AI and OpenRouter
work, and so do servers of your own such as llama.cpp and LM Studio. See [Model
providers](docs/model-providers.md).

Instead of a provider you can connect an assistant that you already use, such as Codex or
OpenCode, [over MCP](docs/mcp.md). It works through your queue when you ask it to.

Two other things use the internet: looking up a book sends its ISBN or title to Open
Library and Google Books, and transcription on your own server downloads its model once.
There is no telemetry.

## What it cannot do yet

- Run on ARM machines such as a Raspberry Pi.
- Read its own full export back in. Backups can be restored, of course.
- Everything on the phone: some settings and parts of the review are only in the web app,
  and a book's barcode only searches there.
- Run on an iPhone as an app. The web app works in its browser, camera included.

## Learn more

- [All documentation](docs/README.md)
- [How it is built](docs/architecture.md)
- [Run it from source, and contribute](CONTRIBUTING.md)
- [Report a vulnerability](SECURITY.md)
- [What changed](CHANGELOG.md)

## Licence

[MIT](LICENSE). The printer catalogue contains data from other projects under the
[Apache 2.0 licence](packages/printer-catalog/NOTICE.md).
