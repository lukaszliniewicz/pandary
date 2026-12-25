# Working on Pandary with a coding agent

[CONTRIBUTING.md](CONTRIBUTING.md) says how to set up, test and lay out a change, and
[docs/quality-policy.md](docs/quality-policy.md) says which checks a change needs. These
rules are for whoever, or whatever, runs commands here.

- Never point a test, a migration or a Compose command at a running installation that holds
  somebody's data. Use the source-build stack and a database of its own.
- Never run Gradle's `connectedDebugAndroidTest` against a phone that holds data. The
  Android Gradle Plugin uninstalls the app afterwards, and its records go with it. Build the
  APKs, install the app with `adb install -r`, install and remove the test APK explicitly,
  and start the instrumentation directly. Use an emulator, or make a complete backup of the
  app's private files first.
- Never write a password, a device's unlock code, a token or a signing key into the
  repository, a log or a commit message.
- Texts people read go through the translation functions, and the check for missing
  translations has to pass. See [Languages](CONTRIBUTING.md#languages).
- Keep analysis output, pictures from test runs and notes out of Git.
