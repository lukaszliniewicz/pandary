# Notifications

Each person can have up to five notification channels in a workspace, under Account,
Notifications. A channel belongs to one account and is never shown to other members.
The API is `/api/v1/notification-channels`. Mail is configured by the operator; see
[Server operations](server-operations.md#mail).

## What is sent and when

The outbox dispatcher looks about once a minute, under an advisory lock.

- **due**: once a day, at the first look after the channel's hour in its own time zone.
  It names what is overdue or due within seven days and was not announced yet. Overdue
  things are repeated on Mondays.
- **low_stock**: at the same hour, what fell below the number to keep since the last
  look. A thing is announced once, and again only after there was enough of it. Things
  that are on the shopping list only because somebody put them there are not announced.
- **review**: when the number of records waiting for review grows, at most once an hour.
- **processing_failed**: one message for all processing runs that failed for good since
  the last message.
- **print_failed**: one message for all print jobs whose last attempt failed and that
  were not queued again.

A channel starts from its creation. Earlier failures and review items are not
announced, and neither is what happened while it was paused. What is due is announced at
its next hour. A message is queued in the outbox as `notification.send` in the
transaction that advances the channel's position, and is dropped after 24 hours.

## Formats

The **email** kind has no address, format or token. It sends only to the account's own
address as it is at sending time, and a person can keep one in each workspace. Its
subject is the title with `Pandary: ` in front. The body holds the lines, the link,
and a link to the notification settings. It needs the operator's mail settings and is
otherwise refused as `mail_not_configured`.

For the webhook kinds the address is https. A host on a private network, and http, need an entry in
`PANDARY_OUTGOING_PRIVATE_HOSTS`, a comma-separated list of host names, addresses and
networks such as `ntfy.home.arpa,192.168.1.0/24`. Only notifications use it. A
model provider reaches a private address when **Allow a private-network endpoint** is on for
that connection; research and metadata requests stay limited to public addresses.

**json** posts to the address exactly as saved, with a bearer token when one is
stored:

```json
{"event": "due", "title": "1 thing is due", "message": "Boiler: service due on 4 January 2027",
 "link": "https://pandary.example.com/due", "workspace": "Home", "count": 1,
 "items": [{"record_id": "0190...", "name": "Boiler", "reason": "service", "date": "2027-01-04"}],
 "sent_at": "2026-12-23T08:00:00+00:00"}
```

**ntfy** takes the topic from the last path segment, so
`https://ntfy.example.com/pandary` posts to `https://ntfy.example.com`:

```json
{"topic": "pandary", "title": "1 thing is due", "message": "Boiler: service due on 4 January 2027",
 "click": "https://pandary.example.com/due"}
```

**gotify** posts to `<address>/message` and needs an application token:

```json
{"title": "1 thing is due", "message": "Boiler: service due on 4 January 2027", "priority": 5,
 "extras": {"client::notification": {"click": {"url": "https://pandary.example.com/due"}}}}
```

## What never leaves the server

A message carries a kind, a count and at most ten items. An item holds a record
identifier, a display name, a reason and a date, or for **low_stock** the count and the
minimum. Photo and document contents,
notes, review suggestions and their values, tokens and other people's channels
are never sent.

The token is stored through the credential vault and is never returned by the
API, which reports only `credential_present`. Delivery errors are short
classifications: the answer's text, the token and the resolved address are never
stored or logged. A refused address or an answer other than 408, 425, 429 or a
5xx is final; those transient answers and connection errors are retried by the
outbox. An email is retried on the same temporary answers, on a connection
failure, and on any 4xx answer to the sign-in or the recipient.
