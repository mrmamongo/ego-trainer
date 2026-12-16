<script lang="ts">
  import { onMount } from 'svelte';
  import { request } from '../api';
  import { getSettings } from '../consoleApi';
  import { dateTime } from '../lib/format';
  import Button from '../lib/components/ui/button/Button.svelte';
  let { entityId = '' }: { entityId?: string } = $props();
  type Change = { id: number; actor: string; actor_id: string; action: string; kind: string; entity_id: string;
    details: Record<string,unknown>; created_at: string };
  let rows = $state<Change[]>([]);
  let query = $state('');
  let applied = '';
  let error = $state('');
  let more = $state(false);
  let busy = $state(false);
  async function load(next = false) {
    if (busy) return;
    busy = true; error = '';
    try {
      if (!next) { applied = query.trim(); rows = []; more = false; }
      const params = new URLSearchParams({q:applied,entity_id:entityId});
      if (next && rows.length) params.set('before', String(rows.at(-1)!.id));
      const result = await request<{events: Change[]; more: boolean}>('GET', '/admin/events?' + params);
      rows = [...rows,...result.events]; more = result.more;
    } catch(e) { error = (e as Error).message; }
    finally { busy = false; }
  }
  async function restore(row: Change) {
    if (!confirm('Вернуть предыдущие значения изменённых полей? Изменение попадёт в журнал.')) return;
    try {
      const snapshot = await getSettings();
      await request('POST','/admin/events/' + row.id + '/restore?revision=' + snapshot.revision);
      await load();
    } catch(e) { error = (e as Error).message; }
  }
  onMount(()=>{void load();});
</script>
<section class="admin-stack">
  <form onsubmit={e=>{e.preventDefault();void load();}}>
    <label class="admin-field">Журнал изменений<input type="search" bind:value={query} placeholder="Автор, действие, тип или ID" /></label>
    <Button type="submit" disabled={busy}>Найти</Button>
  </form>
  {#if error}<div class="admin-notice error" role="alert">{error}</div>{/if}
  {#each rows as row (row.id)}
    <details class="admin-panel">
      <summary><strong>{row.action}</strong> · {row.kind} · {row.entity_id}
        <small>{row.actor || row.actor_id} · {dateTime(row.created_at)}</small>
      </summary>
      <pre>{JSON.stringify(row.details, null, 2)}</pre>
      {#if row.entity_id === 'settings' && row.details.before && Object.keys(row.details.before).length}
        <Button variant="outline" onclick={()=>restore(row)}>Вернуть прежние значения</Button>
      {/if}
    </details>
  {:else}{#if !busy}<p class="admin-state">Изменений пока нет.</p>{/if}{/each}
  {#if more}<Button variant="outline" disabled={busy} onclick={()=>load(true)}>Показать ещё</Button>{/if}
</section>
<style>
  form {display:flex;align-items:end;gap:10px;}
  label {flex:1;min-width:0;}
  summary {cursor:pointer;overflow-wrap:anywhere;}
  small {display:block;margin-top:5px;color:var(--muted-foreground);}
  pre {white-space:pre-wrap;overflow-wrap:anywhere;margin:12px 0;font-size:12px;}
</style>
