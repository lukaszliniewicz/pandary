# Changelog

This file lists the changes that matter to people who run or use Pandary, newest version
first. It starts with the first public release.

Each version has the headings it needs from this list: Added, Changed, Fixed, Removed,
Security, and **Before you upgrade** for anything an operator has to do.

## 0.2.0-alpha.2

### Fixed

- The Android app signs in with a password and a pairing code to a server that uses its
  own certificate. It stopped with "Something went wrong". Scanning the code from
  **Account → Connect a phone** always worked.

### Changed

- The Android app is a download of 9 MB instead of 65.
- On an item's page in the app, the two rows of buttons have headings: Add and Edit.
- The app's page for splitting an item starts with the explanation; its title is in the bar.

## 0.2.0-alpha.1

The first public release: the server with its web app, and the Android app.

### Added

- Records with photos, voice and written notes, properties, categories and tags, in
  places inside places. The Android app works without a connection.
- Search by words, and with a model by meaning and by photo.
- Loans, warranties, service dates, stock with a shopping list, and things made of parts.
- Suggestions from a model of your choice, which wait for your decision.
- Requests in plain words, with a plan to approve before anything changes.
- Accounts, workspaces and roles, two-step sign-in, and links that show one record.
- Labels for Bluetooth label printers.
- CSV in and out, a full export, and an MCP endpoint for assistants.
- English and Polish.
