<script lang="ts">
  import { encode } from "uqr";

  interface Props {
    value: string;
    label: string;
  }

  const { value, label }: Props = $props();

  const code = $derived(encode(value, { border: 4, ecc: "M" }));
  const path = $derived(
    code.data
      .flatMap((row, y) =>
        row.map((dark, x) => (dark ? `M${x} ${y}h1v1h-1z` : "")),
      )
      .join(""),
  );
</script>

<!-- Always dark on white: many cameras do not read an inverted code. -->
<svg
  viewBox={`0 0 ${code.size} ${code.size}`}
  role="img"
  aria-label={label}
  shape-rendering="crispEdges"
>
  <rect width={code.size} height={code.size} fill="white" />
  <path d={path} fill="#111827" />
</svg>

<style>
  svg {
    display: block;
    width: 100%;
    border-radius: 0.6rem;
  }
</style>
