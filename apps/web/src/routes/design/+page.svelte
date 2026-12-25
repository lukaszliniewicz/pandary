<script lang="ts">
  import BookOpen from "@lucide/svelte/icons/book-open";
  import Box from "@lucide/svelte/icons/box";
  import Check from "@lucide/svelte/icons/check";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import Hammer from "@lucide/svelte/icons/hammer";
  import Image from "@lucide/svelte/icons/image";
  import MapPin from "@lucide/svelte/icons/map-pin";
  import MoreHorizontal from "@lucide/svelte/icons/more-horizontal";
  import Sparkles from "@lucide/svelte/icons/sparkles";
  import Wrench from "@lucide/svelte/icons/wrench";
  import PageHeader from "$lib/components/PageHeader.svelte";

  const catalogueRows = [
    {
      title: "Adjustable wrench",
      note: "Red handle; exact size unknown",
      location: "Garage › Blue cabinet › Drawer 2",
      status: "Confirmed",
      icon: Wrench,
    },
    {
      title: "The Left Hand of Darkness",
      note: "Ursula K. Le Guin · Gollancz · ISBN matched",
      location: "Home › Study › Shelf 4",
      status: "Enriched",
      icon: BookOpen,
    },
    {
      title: "Unidentified metal bracket",
      note: "Probably part of garden equipment",
      location: "Shed › Clear box 07",
      status: "Review",
      icon: Hammer,
    },
  ];

  const swatches = [
    ["Canvas", "var(--canvas)"],
    ["Paper", "var(--paper)"],
    ["Raised", "var(--raised)"],
    ["Accent", "var(--accent)"],
    ["Positive", "var(--positive)"],
    ["Warning", "var(--warning)"],
  ];
</script>

<svelte:head>
  <title>Design fixture — Pandary</title>
</svelte:head>

<PageHeader
  title="Pandary visual system"
  description="Representative content for deterministic light, dark, desktop, and phone checks. Nothing on this page is catalogue data."
>
  <span class="status-pill accent"><Sparkles size={14} /> Pandrator family</span
  >
</PageHeader>

<section class="fixture-section">
  <div class="section-heading">
    <div>
      <h2>Semantic colour</h2>
      <p>Components consume roles, never literal theme colours.</p>
    </div>
  </div>
  <div class="swatch-grid">
    {#each swatches as swatch (swatch[0])}
      <div class="card swatch">
        <span style:background={swatch[1]}></span>
        <strong>{swatch[0]}</strong>
        <small>{swatch[1]}</small>
      </div>
    {/each}
  </div>
</section>

<section class="fixture-section">
  <div class="section-heading">
    <div>
      <h2>Catalogue density</h2>
      <p>Useful metadata stays scannable without oversized dashboard cards.</p>
    </div>
    <div class="chip-row">
      <span class="chip active">Everything</span>
      <span class="chip">Books</span>
      <span class="chip">Tools</span>
    </div>
  </div>
  <div class="card">
    {#each catalogueRows as row (row.title)}
      {@const Icon = row.icon}
      <article class="list-row">
        <span class="fixture-thumb"><Icon size={21} /></span>
        <div class="row-copy">
          <strong>{row.title}</strong>
          <small>{row.note}</small>
          <span class="row-location"><MapPin size={12} /> {row.location}</span>
        </div>
        {#if row.status === "Confirmed"}
          <span class="status-pill positive"
            ><Check size={13} /> {row.status}</span
          >
        {:else if row.status === "Review"}
          <span class="status-pill warning"
            ><CircleAlert size={13} /> {row.status}</span
          >
        {:else}
          <span class="status-pill accent"
            ><Sparkles size={13} /> {row.status}</span
          >
        {/if}
        <button
          class="icon-button row-menu"
          type="button"
          aria-label={"Actions for " + row.title}
        >
          <MoreHorizontal size={17} />
        </button>
      </article>
    {/each}
  </div>
</section>

<div class="two-column fixture-section">
  <section class="card">
    <div class="card-header">
      <div>
        <h2>AI proposal</h2>
        <p class="muted small-copy">
          Evidence and confidence remain beside the change.
        </p>
      </div>
      <span class="status-pill warning">Needs review</span>
    </div>
    <div class="proposal">
      <div class="proposal-media">
        <Image size={25} /><span>IMG_2481.jpg</span>
      </div>
      <dl>
        <div>
          <dt>Name</dt>
          <dd>Combination wrench</dd>
        </div>
        <div>
          <dt>Material</dt>
          <dd>Chrome-vanadium steel</dd>
        </div>
        <div>
          <dt>Domain</dt>
          <dd>Hand tools › Wrenches</dd>
        </div>
      </dl>
      <div class="proposal-actions">
        <button class="button" type="button">Keep rough record</button>
        <button class="button primary" type="button"
          ><Check size={16} /> Accept proposal</button
        >
      </div>
    </div>
  </section>

  <section class="card">
    <div class="card-header">
      <div>
        <h2>Location tree</h2>
        <p class="muted small-copy">
          One containment primitive; configurable names and kinds.
        </p>
      </div>
    </div>
    <div class="tree" role="tree" aria-label="Example location hierarchy">
      <div class="tree-row level-0">
        <MapPin size={16} /><strong>Home</strong><span>146</span>
      </div>
      <div class="tree-row level-1">
        <Box size={16} /><strong>Study</strong><span>82</span>
      </div>
      <div class="tree-row level-2 selected">
        <Box size={16} /><strong>Shelf 4</strong><span>31</span>
      </div>
      <div class="tree-row level-1">
        <Box size={16} /><strong>Garage</strong><span>64</span>
      </div>
      <div class="tree-row level-2">
        <Box size={16} /><strong>Blue cabinet</strong><span>22</span>
      </div>
    </div>
  </section>
</div>

<style>
  .fixture-section + .fixture-section {
    margin-top: 2rem;
  }

  .swatch-grid {
    display: grid;
    grid-template-columns: repeat(6, minmax(0, 1fr));
    gap: 0.7rem;
  }

  .swatch {
    display: grid;
    gap: 0.25rem;
    padding: 0.55rem;
  }

  .swatch > span {
    min-height: 4rem;
    margin-bottom: 0.25rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
  }

  .swatch strong {
    padding-inline: 0.15rem;
    font-size: 0.78rem;
  }

  .swatch small {
    padding-inline: 0.15rem;
    overflow: hidden;
    color: var(--muted);
    font-size: 0.66rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .fixture-thumb {
    display: grid;
    flex: 0 0 3.1rem;
    width: 3.1rem;
    height: 3.1rem;
    place-items: center;
    border: 1px solid var(--line);
    border-radius: 0.72rem;
    background: var(--raised);
    color: var(--accent);
  }

  .row-location {
    display: flex;
    align-items: center;
    gap: 0.25rem;
    margin-top: 0.26rem;
    color: var(--faint);
    font-size: 0.69rem;
  }

  .proposal {
    padding: 1.15rem;
  }

  .proposal-media {
    display: flex;
    min-height: 6rem;
    align-items: center;
    justify-content: center;
    gap: 0.5rem;
    border: 1px dashed var(--line-strong);
    border-radius: 0.8rem;
    background: var(--raised);
    color: var(--muted);
  }

  .proposal dl {
    display: grid;
    gap: 0;
    margin: 1rem 0;
  }

  .proposal dl div {
    display: grid;
    grid-template-columns: 7rem 1fr;
    gap: 0.75rem;
    padding: 0.65rem 0;
    border-bottom: 1px solid var(--line);
  }

  .proposal dt {
    color: var(--muted);
    font-size: 0.76rem;
    font-weight: 650;
  }

  .proposal dd {
    margin: 0;
    font-weight: 620;
  }

  .proposal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }

  .tree {
    padding: 0.7rem;
  }

  .tree-row {
    display: flex;
    min-height: 2.65rem;
    align-items: center;
    gap: 0.55rem;
    padding: 0 0.65rem;
    border-radius: 0.62rem;
    color: var(--muted);
  }

  .tree-row strong {
    color: var(--ink);
    font-size: 0.82rem;
  }

  .tree-row span {
    margin-left: auto;
    font-size: 0.72rem;
  }

  .tree-row.level-1 {
    padding-left: 1.6rem;
  }

  .tree-row.level-2 {
    padding-left: 2.55rem;
  }

  .tree-row.selected {
    background: var(--accent-wash);
    color: var(--accent-ink);
  }

  @media (max-width: 1050px) {
    .swatch-grid {
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }
  }

  @media (max-width: 680px) {
    .swatch-grid {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .list-row {
      align-items: flex-start;
      flex-wrap: wrap;
    }

    .list-row .row-copy {
      flex-basis: calc(100% - 4.2rem);
    }

    .list-row .status-pill {
      margin-left: 4rem;
    }

    .row-menu {
      margin-left: auto;
    }

    .proposal-actions {
      display: grid;
    }
  }
</style>
