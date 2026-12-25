# Security policy

## Reporting a vulnerability

Please do not open a public issue. On GitHub, open this repository's
**Security and quality** tab (it may be under the "…" menu), choose
**Report a vulnerability**, fill in the form and submit it. Only you and I can see the
report.

It helps to include:

- the version, or the commit you built from;
- how Pandary is reached: private network, own domain, or a development setup;
- the steps to reproduce the problem, and what an attacker gains;
- logs or screenshots with passwords, tokens, setup codes and personal records removed.

I maintain Pandary alone and cannot promise a fixed response time. I will confirm that I
have read the report, tell you whether I can reproduce it, and agree with you when to
publish the details. I will credit you unless you prefer otherwise.

## Supported versions

Fixes go into the newest version. Please upgrade to it before you report a problem, if you
can.

## What counts

Anything that lets someone read, change or destroy data they should not reach is in
scope, for example:

- getting past sign-in, workspace separation or roles;
- reading stored provider credentials, keys, backups or original files;
- getting a client to trust the wrong server through discovery or pairing;
- making the server call internal addresses through a provider, research tool or import;
- text in a photo, document or web page that makes AI processing act beyond its
  permissions.

An administrator of the host can read everything on it, and plain-HTTP mode is for
development only. Neither is a vulnerability by itself.
