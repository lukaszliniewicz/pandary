<script lang="ts">
  import { resolve } from "$app/paths";
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import Download from "@lucide/svelte/icons/download";
  import Globe2 from "@lucide/svelte/icons/globe-2";
  import ShieldCheck from "@lucide/svelte/icons/shield-check";
  import Smartphone from "@lucide/svelte/icons/smartphone";
  import TriangleAlert from "@lucide/svelte/icons/triangle-alert";
  import WifiOff from "@lucide/svelte/icons/wifi-off";
  import { onMount } from "svelte";
  import { encode } from "uqr";
  import { fetchPublicPairingUri } from "$lib/helpPairingQr";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";

  type PairingArtifactState = "loading" | "available" | "unavailable";

  let pairingArtifactState = $state<PairingArtifactState>("loading");
  let pairingUri = $state<string | null>(null);
  let pairingCopyStatus = $state("");
  let copyingPairingUri = $state(false);
  let disposed = false;

  const pairingQr = $derived.by(() => {
    if (pairingUri === null) return null;
    try {
      return encode(pairingUri, { border: 4, ecc: "M" });
    } catch {
      return null;
    }
  });
  const pairingQrModules = $derived(pairingQr?.data.flat() ?? []);

  onMount(() => {
    const controller = new AbortController();
    void fetchPublicPairingUri(fetch, controller.signal)
      .then((uri) => {
        if (disposed) return;
        pairingUri = uri;
        pairingArtifactState = uri === null ? "unavailable" : "available";
      })
      .catch(() => {
        if (disposed) return;
        pairingUri = null;
        pairingArtifactState = "unavailable";
      });
    return () => {
      disposed = true;
      controller.abort();
    };
  });

  async function copyPairingUri() {
    if (pairingUri === null || copyingPairingUri || disposed) return;
    const uri = pairingUri;
    copyingPairingUri = true;
    try {
      await navigator.clipboard.writeText(uri);
      if (!disposed) pairingCopyStatus = t("Pairing URI copied.");
    } catch {
      if (!disposed)
        pairingCopyStatus = t(
          "Copy is unavailable here; download the file or paste the URI manually.",
        );
    } finally {
      if (!disposed) copyingPairingUri = false;
    }
  }
</script>

<svelte:head>
  <title>{t("Connection and server help — Pandary")}</title>
  <meta
    name="description"
    content={t(
      "Connect safely to a private Pandary server, pair Android, or configure a public domain.",
    )}
  />
</svelte:head>

<section class="help-page" aria-labelledby="help-title">
  <a class="back-link" href={resolve("/")}
    ><ArrowLeft size={16} /> {t("Back to Pandary")}</a
  >

  <header class="help-hero">
    <p class="eyebrow">{t("Connection and server help")}</p>
    <h1 id="help-title">{t("Connect Pandary safely.")}</h1>
    <p>
      {t(
        "Start with the short phone pairing guide below. Open any other section when you need the details about certificates, private networks, or a public domain.",
      )}
    </p>
  </header>

  <div class="help-sections">
    <details class="help-section card" open>
      <summary>
        <span class="card-icon"><Smartphone size={22} /></span>
        <span class="summary-copy">
          <span class="eyebrow">{t("Getting started")}</span>
          <strong>{t("Connect a phone")}</strong>
          <small>{t("Pair Android with this exact server.")}</small>
        </span>
      </summary>
      <div class="help-section-body">
        <p>
          <Rich
            parts={rich(
              "Open Android's <strong>Server & account</strong> screen, scan the QR code below (or paste the pairing URI), then compare the CA fingerprint before confirming trust.",
            )}
          />
        </p>
        <p>
          <Rich
            parts={rich(
              "If you are already signed in, the same QR code is available at <link>Account → Connect a phone</link>.",
            )}
            >{#snippet link(text)}<a href={resolve("/account#connect-phone")}
                >{text}</a
              >{/snippet}</Rich
          >
        </p>
        <p>
          {t(
            "The app stores the exact origin, installation ID, and CA together; mDNS results alone cannot authorise a login target. Scanning only fills the pairing field: inspect the fingerprint and check the confirmation box yourself before signing in.",
          )}
        </p>
        {#if pairingArtifactState === "available" && pairingUri !== null}
          {#if pairingQr !== null}
            <figure class="pairing-qr-card">
              <div
                class="pairing-qr"
                role="img"
                aria-label={t("Android pairing QR code")}
                style:--qr-columns={pairingQr.size}
              >
                {#each pairingQrModules as dark, index (index)}
                  <span class:dark class="qr-module" aria-hidden="true"></span>
                {/each}
              </div>
              <figcaption>
                {t("Scan this QR code from Android's server sign-in screen.")}
              </figcaption>
            </figure>
          {:else}
            <p class="fingerprint-note">
              {t(
                "This pairing URI is available but is too large to render as a QR code. Download or copy it instead.",
              )}
            </p>
          {/if}
          <div
            class="pairing-actions"
            aria-label={t("Android pairing artifact actions")}
          >
            <button
              class="button small"
              type="button"
              disabled={copyingPairingUri}
              onclick={copyPairingUri}>{t("Copy pairing URI")}</button
            >
            <a
              class="button small ghost"
              href="/pandary-pairing.txt"
              rel="external"
              download="pandary-pairing.txt">{t("Download pairing file")}</a
            >
          </div>
          <p class="fingerprint-note" aria-live="polite">
            {pairingCopyStatus ||
              t(
                "Or paste the URI manually into Android. Compare the fingerprint before confirming it.",
              )}
          </p>
        {:else if pairingArtifactState === "unavailable"}
          <p class="fingerprint-note">
            {t(
              "The QR/URI is unavailable here. Use the protected server file or paste the pairing URI manually; this is expected for public-domain and HTTP modes.",
            )}
          </p>
        {:else}
          <p class="fingerprint-note">
            {t("Loading the local Android pairing QR/URI…")}
          </p>
        {/if}
      </div>
    </details>

    <details class="help-section card">
      <summary>
        <span class="card-icon"><ShieldCheck size={22} /></span>
        <span class="summary-copy">
          <span class="eyebrow">{t("Default private setup")}</span>
          <strong>{t("Local HTTPS without public DNS")}</strong>
          <small>{t("Use a private server on your local network.")}</small>
        </span>
      </summary>
      <div class="help-section-body">
        <p>
          <Rich
            parts={rich(
              "A server at home usually has the address <code>https://pandary.local</code>. It has a certificate authority (CA) of its own, and announces its exact HTTPS address on the local network.",
            )}
          />
        </p>
        <p>
          <Rich
            parts={rich(
              "Discovery is a convenience, not proof that a server is yours. Guest Wi-Fi, VLANs, VPNs, client isolation, and some routers can block multicast or <code>.local</code> name resolution. Use the exact origin from the installer or pairing record when discovery is absent.",
            )}
          />
        </p>
      </div>
    </details>

    <details class="help-section card">
      <summary>
        <span class="card-icon"><Download size={22} /></span>
        <span class="summary-copy">
          <span class="eyebrow">{t("Browser trust, once")}</span>
          <strong>{t("Enroll the local CA deliberately")}</strong>
          <small>{t("Trust the private certificate on each browser.")}</small>
        </span>
      </summary>
      <div class="help-section-body">
        <p>
          {t(
            "A browser will warn on its first visit because this private CA is not a public Internet CA. Download its certificate, then enroll it in the trust store you use for this private server. The precise enrollment flow varies by device and browser, so follow the trust-store guidance for yours rather than bypassing a warning forever.",
          )}
        </p>
        <a class="button small" href="/pandary-local-ca.pem" rel="external"
          ><Download size={16} /> {t("Download local CA certificate")}</a
        >
        <p class="fingerprint-note">
          <Rich
            parts={rich(
              "If a browser will not download it before enrollment, a server administrator can obtain the same non-secret file at <code>/etc/pandary/caddy-root-ca.pem</code> and transfer it through a channel whose source can be verified.",
            )}
          />
        </p>
        <p class="fingerprint-note">
          <Rich
            parts={rich(
              "Before enrollment, compare its SHA-256 fingerprint with the installer output or <code>/etc/pandary/pairing.json</code>. The CA is what lets a client recognise this server, so authenticate that comparison; do not accept a certificate merely because it arrived on the LAN.",
            )}
          />
        </p>
      </div>
    </details>

    <details class="help-section card">
      <summary>
        <span class="card-icon"><Smartphone size={22} /></span>
        <span class="summary-copy">
          <span class="eyebrow">{t("Android pairing details")}</span>
          <strong>{t("Bind the app to this exact server")}</strong>
          <small>{t("Verify the pairing identity before signing in.")}</small>
        </span>
      </summary>
      <div class="help-section-body">
        <p>
          <Rich
            parts={rich(
              "The installer creates a non-secret pairing URI/file at <code>/etc/pandary/pandary-pairing.txt</code>. In Android, paste the URI or choose <strong>Import pairing file</strong>, inspect the displayed CA fingerprint, and confirm it only after comparing it with the installer or <code>pairing.json</code>.",
            )}
          />
        </p>
        <p>
          {t(
            "The app stores the exact origin, installation ID, and CA together; mDNS results alone cannot authorise a login target. Scanning only fills the pairing field: inspect the fingerprint and check the confirmation box yourself before signing in.",
          )}
        </p>
      </div>
    </details>

    <details class="help-section card">
      <summary>
        <span class="card-icon"><Globe2 size={22} /></span>
        <span class="summary-copy">
          <span class="eyebrow">{t("Optional public address")}</span>
          <strong>{t("Use a domain when you need Internet access")}</strong>
          <small>{t("Choose public TLS explicitly for remote access.")}</small>
        </span>
      </summary>
      <div class="help-section-body">
        <p>
          {t(
            "Point DNS at the server and make ports 80 and 443 reachable before installing. Then choose public TLS explicitly; Caddy obtains and renews the normal ACME/Let's Encrypt certificate.",
          )}
        </p>
        <pre><code
            >sudo pandaryctl install \
  --manifest ./pandary-release-vVERSION.manifest.json \
  --manifest-sha256 PUBLISHED_MANIFEST_SHA256 \
  --tls-mode public \
  --public-origin https://pandary.example</code
          ></pre>
        <p>
          {t(
            "Public TLS uses ordinary platform HTTPS trust, so it does not create a private-CA pairing file. Enter or discover the verified HTTPS origin normally.",
          )}
        </p>
      </div>
    </details>

    <details class="help-section card">
      <summary>
        <span class="card-icon"><WifiOff size={22} /></span>
        <span class="summary-copy">
          <span class="eyebrow">{t("Recovery and changes")}</span>
          <strong>{t("Keep the server identity with its backup")}</strong>
          <small
            >{t("What to check when a phone or browser cannot connect.")}</small
          >
        </span>
      </summary>
      <div class="help-section-body">
        <p>
          {t(
            "Pandary backups preserve the installation identity, Caddy state, and private CA together. A normal restore therefore keeps the existing origin and pairings. If you intentionally replace the identity or CA, treat it as a new server identity and pair clients again—do not paper over the change with a browser exception.",
          )}
        </p>
        <p>
          <Rich
            parts={rich(
              "If a phone cannot connect, first confirm the exact origin, TCP 443, the local firewall, and whether the network allows multicast. Discovery can fail while a manually entered paired origin still works. Run <code>sudo pandaryctl doctor</code> for the server-side checks.",
            )}
          />
        </p>
      </div>
    </details>

    <details class="help-section warning-card">
      <summary>
        <TriangleAlert size={21} />
        <span class="summary-copy">
          <strong>{t("HTTP is a deliberate development-only mode")}</strong>
          <small>{t("Never use it for credentials or trust assertions.")}</small
          >
        </span>
      </summary>
      <div class="help-section-body">
        <p>
          <Rich
            parts={rich(
              "Use <code>--tls-mode http</code> only for temporary local development. It requires an explicit origin and must never carry credentials, tokens, or trust assertions. It is not a fallback for a private HTTPS setup.",
            )}
          />
        </p>
      </div>
    </details>
  </div>

  <nav class="help-links" aria-label={t("Connection help links")}>
    <a class="button" href={resolve("/login")}>{t("Sign in")}</a>
    <a class="button ghost" href={resolve("/setup")}
      >{t("Set up a new server")}</a
    >
  </nav>
</section>

<style>
  .help-page {
    width: min(100%, 76rem);
    min-height: 100vh;
    margin: 0 auto;
    padding: clamp(1.4rem, 4vw, 4rem);
  }
  .back-link {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    color: var(--muted);
    font-size: 0.82rem;
    font-weight: 650;
  }
  .back-link:hover {
    color: var(--accent-ink);
  }
  .help-hero {
    max-width: 49rem;
    margin: clamp(2rem, 7vw, 5.5rem) 0 2.4rem;
  }
  .help-hero > p:last-child {
    max-width: 43rem;
    margin: 1rem 0 0;
    color: var(--muted);
    font-size: 1.05rem;
  }
  .help-sections {
    display: grid;
    gap: 0.75rem;
  }
  .help-section {
    overflow: hidden;
  }
  .help-section > summary {
    display: flex;
    align-items: center;
    gap: 0.95rem;
    padding: 1rem 1.2rem;
    cursor: pointer;
    list-style: none;
  }
  .help-section > summary::-webkit-details-marker {
    display: none;
  }
  .help-section > summary::after {
    flex: 0 0 auto;
    margin-left: auto;
    color: var(--muted);
    content: "+";
    font-size: 1.25rem;
    line-height: 1;
  }
  .help-section[open] > summary::after {
    content: "−";
  }
  .help-section > summary:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .summary-copy {
    display: grid;
    min-width: 0;
    gap: 0.15rem;
  }
  .summary-copy strong {
    color: var(--ink);
    font-size: 1rem;
  }
  .summary-copy small {
    color: var(--muted);
    font-size: 0.78rem;
  }
  .help-section-body {
    padding: 0 1.2rem 1.25rem 4.85rem;
  }
  .help-section-body p {
    margin: 0.7rem 0 0;
    color: var(--muted);
  }
  .help-section-body :global(code),
  .warning-card :global(code) {
    padding: 0.1rem 0.28rem;
    border-radius: 0.28rem;
    background: var(--raised);
    color: var(--ink);
    font-size: 0.88em;
  }
  .help-section-body p :global(code),
  .warning-card p :global(code) {
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .card-icon {
    display: grid;
    width: 2.7rem;
    height: 2.7rem;
    place-items: center;
    border-radius: 0.8rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .help-section-body .button {
    margin-top: 0.95rem;
  }
  .fingerprint-note {
    font-size: 0.82rem;
  }
  .pairing-qr-card {
    display: grid;
    width: min(100%, 22rem);
    margin: 1rem 0 0;
    padding: 0.85rem;
    gap: 0.65rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: white;
  }
  .pairing-qr {
    display: grid;
    width: 100%;
    aspect-ratio: 1;
    grid-template-columns: repeat(var(--qr-columns), minmax(0, 1fr));
    overflow: hidden;
    background: white;
  }
  .qr-module {
    min-width: 0;
    min-height: 0;
    background: white;
  }
  .qr-module.dark {
    background: #111827;
  }
  .pairing-qr-card figcaption {
    color: #1f2937;
    font-size: 0.8rem;
  }
  .pairing-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.6rem;
    margin-top: 0.85rem;
  }
  .pairing-actions .button {
    margin-top: 0;
  }
  pre {
    margin: 1rem 0 0;
    padding: 0.9rem;
    overflow-x: auto;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
    color: var(--ink);
    font-size: 0.77rem;
    line-height: 1.55;
  }
  pre code {
    padding: 0;
    background: transparent;
  }
  .warning-card {
    border: 1px solid color-mix(in srgb, var(--warning) 36%, var(--line));
    border-radius: 1rem;
    background: var(--warning-wash);
    color: var(--warning);
  }
  .warning-card > summary {
    color: var(--warning);
  }
  .warning-card .summary-copy strong,
  .warning-card .help-section-body p {
    color: var(--ink);
  }
  .help-links {
    display: flex;
    flex-wrap: wrap;
    gap: 0.65rem;
    margin-top: 1.5rem;
  }
  @media (max-width: 760px) {
    .help-page {
      padding: 1.4rem;
    }
    .help-hero {
      margin-top: 3rem;
    }
  }
  @media (max-width: 480px) {
    .help-section-body {
      padding-left: 1.2rem;
    }
  }
</style>
