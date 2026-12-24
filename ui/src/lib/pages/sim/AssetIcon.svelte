<!-- A simulated asset's icon, from the listing of its first market; the initial stands in until it loads or when there is none. -->
<script lang="ts">
  import CatalogueIcon from '$lib/components/CatalogueIcon.svelte'
  import { loadMarketListing, parseMarketId } from '$lib/markets'
  import type { AssetData } from '$lib/sim'

  export let asset: AssetData

  let icon: string | undefined
  $: load(asset.markets[0])

  async function load(market: string | undefined) {
    const ref = market ? parseMarketId(market) : null
    if (!ref) return
    try {
      const listing = await loadMarketListing(ref.account)
      const entry = listing.exchanges.find(e => e.id === ref.exchange)?.markets.find(m => m.id === ref.market)
      icon = entry ? listing.assets[entry.base]?.icon : undefined
    } catch {
      // No listing: the initial is enough.
    }
  }
</script>

<CatalogueIcon src={icon} label={asset.id} />
