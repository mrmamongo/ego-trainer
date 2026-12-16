<script lang="ts">
  import { onMount } from 'svelte';
  import { request } from '../api';
  import { dateTime } from '../lib/format';
  import Button from '../lib/components/ui/button/Button.svelte';

  let { studentId = '', onChanged }: { studentId?: string; onChanged?: () => Promise<void> } = $props();
  type Entry = {
    created_at: string; username: string; model: string; purpose: string; usd: string;
    actor: string | null; reason: string; input_tokens: number; output_tokens: number; estimated: boolean;
  };
  type Portion = { rows: Entry[]; more: boolean };
  let students = $state<{id:string;username:string}[]>([]);
  let pupil = $state('');
  let model = $state('');
  let start = $state('');
  let end = $state('');
  let rows = $state<Entry[]>([]);
  let more = $state(false);
  let error = $state('');
  let busy = $state(false);
  let amount = $state<number | undefined>();
  let reason = $state('');
  let previous: { amount_usd: number; reason: string; request_id: string } | undefined;
  let lastQuery = '';

  async function load(append = false) {
    if (busy) return;
    busy = true;
    error = '';
    try {
      if (!append) {
        const params = new URLSearchParams({ student_id: studentId || pupil, model: model.trim() });
        if (start) params.set('start', start);
        if (end) params.set('end', end);
        lastQuery = params.toString();
        rows = [];
        more = false;
      }
      const page = await request<Portion>('GET', '/admin/ai/ledger?' + lastQuery + '&offset=' + rows.length);
      rows = [...rows, ...page.rows];
      more = page.more;
    } catch (e) { error = (e as Error).message; }
    finally { busy = false; }
  }
  async function adjust(event: SubmitEvent) {
    event.preventDefault();
    if (!amount || !reason.trim() || busy) return;
    if (!confirm('Провести корректировку на ' + amount + ' USD?')) return;
    if (previous?.amount_usd !== amount || previous.reason !== reason.trim()) {
      previous = { amount_usd: amount, reason: reason.trim(), request_id: crypto.randomUUID() };
    }
    busy = true;
    try {
      await request('POST', '/admin/ai/students/' + encodeURIComponent(studentId) + '/adjustments', previous);
      previous = undefined; amount = undefined; reason = '';
      model = start = end = '';
      await onChanged?.();
    } catch (e) { error = (e as Error).message; return; }
    finally { busy = false; }
    await load();
  }
  async function download() {
    if (busy) return;
    busy = true;
    error = '';
    try {
      const file = await request<Blob>('GET', '/admin/ai/ledger?' + lastQuery + '&export_csv=true');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(file);
      link.download = 'cogito-ai.csv';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch (e) { error = (e as Error).message; }
    finally { busy = false; }
  }
  onMount(() => {
    void load();
    if (!studentId) request<{people:typeof students}>('GET','/admin/learning')
      .then(data => students = data.people).catch(e => error = e.message);
  });
</script>

<section class="admin-stack">
  <div class="admin-section-head"><h2>Бюджет тьютора</h2>
    <Button variant="outline" onclick={download} disabled={!rows.length || busy}>Выгрузить все результаты в CSV</Button>
  </div>
  {#if error}<div class="admin-notice error" role="alert">{error}</div>{/if}
  {#if studentId}
    <form class="admin-panel filters" onsubmit={adjust}>
      <label class="admin-field">Корректировка, USD<input type="number" step="0.000001" min="-10000" max="10000" bind:value={amount} placeholder="−1 или +1" required /></label>
      <label class="admin-field">Причина<input bind:value={reason} maxlength="500" required /></label>
      <Button type="submit" disabled={busy || !amount || !reason.trim()}>Провести</Button>
    </form>
  {/if}
  <form class="filters" onsubmit={event=>{event.preventDefault(); void load();}}>
    {#if !studentId}<label class="admin-field">Пользователь<select bind:value={pupil}><option value="">Все</option>{#each students as user}<option value={user.id}>{user.username}</option>{/each}</select></label>{/if}
    <label class="admin-field">Модель<input bind:value={model} placeholder="Все модели" /></label>
    <label class="admin-field">С даты, UTC<input type="date" bind:value={start} /></label>
    <label class="admin-field">По дату, UTC<input type="date" bind:value={end} /></label>
    <Button type="submit" disabled={busy}>Показать</Button>
  </form>
  {#if rows.length}
    <div class="admin-table-wrap"><table class="admin-table">
      <thead><tr><th>Дата</th><th>Ученик</th><th>Операция</th><th>Модель</th><th>Вход / выход</th><th>USD</th><th>Основание</th></tr></thead>
      <tbody>{#each rows as row}<tr>
        <td>{dateTime(row.created_at)}</td><td>{row.username}</td><td>{row.purpose}</td><td>{row.model || '—'}</td>
        <td>{row.input_tokens} / {row.output_tokens}</td><td>{row.usd}{row.estimated ? ' (оценка)' : ''}</td>
        <td>{row.reason}{row.actor ? ' · ' + row.actor : ''}</td>
      </tr>{/each}</tbody>
    </table></div>
    {#if more}<Button variant="outline" onclick={()=>load(true)} disabled={busy}>Загрузить ещё</Button>{/if}
  {:else if !busy && !error}<div class="admin-state">За выбранный период операций нет.</div>{/if}
</section>
<style>
  .filters {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(150px,100%),1fr));align-items:end;gap:12px;}
  .admin-field {min-width:0;}
  td {overflow-wrap:anywhere;}
</style>
