<script lang="ts">
  import { onMount } from 'svelte';
  import { request } from '../api';
  import { dateTime } from '../lib/format';
  import Button from '../lib/components/ui/button/Button.svelte';

  type Result = { status: string; passed_tests: number | null; total_tests: number | null };
  type Row = Result & {
    task_id: string; title: string | null; student_id: string; username: string;
    version: string; effective_version: string | null; last_run_at: string | null;
    attempts: number; understanding: string | null; defense_required: boolean;
    credited: boolean; manual_credit: boolean; review_status: string;
    run_id: string | null; decision_id: number | null; action: string | null;
  };
  type Event = { id: number; actor_name: string; created_at: string };
  type Attempt = Result & { id: string; version: string; source: string; created_at: string };
  type Detail = Attempt & {
    student_id: string; task_id: string; username: string; title: string | null;
    log: string; files: Record<string, string> | null; code: string | null;
    can_recheck: boolean; current: Row | null; attempts: Attempt[];
    evidence: { stage: string; quote: string }[]; submission_id: string | null;
    decisions: (Event & { action: string; reason: string; undo_of: number | null })[];
    rechecks: (Event & Result & { log: string })[];
  };
  let { studentId, waiting = false }: { studentId?: string; waiting?: boolean } = $props();
  const statuses: Record<string, string> = {
    passed: 'Пройдены', partial: 'Частично', failed: 'Не пройдены', timeout: 'Тайм-аут',
    error: 'Ошибка', stale: 'Устарела', no_tests: 'Нет тестов', new: 'Нет результата',
  };
  const sources: Record<string, string> = {
    server: 'Серверная проверка', push: 'Отчёт клиента', legacy: 'Источник не записан',
  };
  const actions: Record<string, string> = {
    credit: 'Зачесть вручную', return: 'Вернуть на доработку',
    redefend: 'Назначить повторную защиту', undo: 'Отменить решение',
  };
  const eventLabels: Record<string, string> = {
    credit: 'Ручной зачёт', return: 'На доработку', redefend: 'Повторная защита', undo: 'Отмена решения',
  };
  let rows = $state<Row[]>([]);
  let filter = $state<string>();
  const defaultFilter = $derived(waiting ? 'waiting' : 'current');
  let query = $state('');
  let detail = $state<Detail | null>(null);
  let busy = $state(false);
  let error = $state('');
  let action = $state('');
  let reason = $state('');
  let compareWith = $state('');
  let diff = $state<string | null>(null);
  let selectedFile = $state('');
  let page = $state(1);
  const pageSize = 25;
  const pending = $derived(rows.filter(row => row.review_status === 'needs_review').length);
  const filtered = $derived(rows.filter(row => {
    const selection = filter ?? defaultFilter;
    if (selection === 'current' && !row.effective_version) return false;
    if (selection === 'waiting' && (!row.effective_version || !['needs_review','defense'].includes(row.review_status))) return false;
    if (!['current','all','waiting'].includes(selection) && row.review_status !== selection) return false;
    return [row.username, row.task_id, row.title].join(' ').toLowerCase().includes(query.trim().toLowerCase());
  }));
  const pageCount = $derived(Math.max(1, Math.ceil(filtered.length / pageSize)));
  const visible = $derived(filtered.slice((page - 1) * pageSize, page * pageSize));

  function tests(result: Result): string {
    const label = statuses[result.status] || result.status;
    return result.total_tests ? `${label} · ${result.passed_tests}/${result.total_tests}` : label;
  }

  function defense(row: Row): string {
    if (row.understanding === 'confirmed') return 'Подтверждена';
    if (!row.defense_required) return 'Не требуется';
    if (row.understanding === 'needs_review') return 'Нужен разбор';
    if (row.understanding === 'pending') return 'Ждёт защиты';
    return 'Нет сдачи для защиты';
  }

  function outcome(row: Row): string {
    if (!row.effective_version) return 'История';
    if (row.manual_credit) return 'Зачтено вручную';
    if (row.credited) return 'Зачтено';
    if (row.review_status === 'returned') return 'На доработке';
    if (row.review_status === 'needs_review') return 'Нужен разбор';
    if (row.review_status === 'defense') return 'Ждёт защиты';
    return 'Не зачтено';
  }

  async function perform(work: () => Promise<void>) {
    if (busy) return;
    busy = true;
    error = '';
    try { await work(); }
    catch (cause) { error = (cause as Error).message; }
    finally { busy = false; }
  }

  async function loadRows() {
    const params = studentId ? '?student_id=' + encodeURIComponent(studentId) : '';
    rows = await request<Row[]>('GET', '/admin/reviews' + params);
    if (page > pageCount) page = pageCount;
  }

  function endpoint(id: string) { return '/admin/reviews/' + encodeURIComponent(id); }

  async function open(id: string) {
    detail = await request<Detail>('GET', endpoint(id));
    selectedFile = Object.keys(detail.files || {})[0] || '';
    action = reason = compareWith = '';
    diff = null;
  }

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    const item = detail;
    if (!item || !action || !reason.trim()) return;
    await perform(async () => {
      await request('POST', endpoint(item.id) + '/decisions', {
        action, reason: reason.trim(), expected_event_id: item.decisions[0]?.id ?? 0,
      });
      await open(item.id);
      await loadRows();
    });
  }

  async function replay(item: Detail) {
    await perform(async () => {
      await request('POST', endpoint(item.id) + '/recheck');
      await open(item.id);
    });
  }

  async function compare(item: Detail) {
    await perform(async () => {
      diff = null;
      const path = endpoint(item.id) + '/compare/' + encodeURIComponent(compareWith);
      diff = (await request<{ diff: string }>('GET', path)).diff;
    });
  }

  onMount(() => { void perform(loadRows); });
</script>

<section class="admin-stack reviews" aria-label="Проверки и зачёты">
  <div class="admin-section-head">
    <h2>{studentId ? 'Проверки ученика' : 'Проверки и зачёты'}</h2>
    <Button variant="outline" disabled={busy} onclick={() => perform(async () => {
      await loadRows();
      if (detail) await open(detail.id);
    })}>{busy ? 'Загрузка…' : 'Обновить'}</Button>
  </div>
  {#if error}<p class="admin-notice error" role="alert">{error}</p>{/if}
  {#if detail}
    {@const item = detail}
    <div class="bar">
      <Button variant="outline" disabled={busy} onclick={() => { detail = null; error = ''; }}>К списку</Button>
      <h3>{item.username} · {item.task_id} · {item.title || 'Проверка'}</h3>
    </div>
    <div class="admin-panel card">
      <label class="admin-field">Попытки ученика
        <select value={item.id} disabled={busy} onchange={event => {
          const id = event.currentTarget.value;
          void perform(() => open(id));
        }}>
          {#each item.attempts as attempt (attempt.id)}
            <option value={attempt.id}>{dateTime(attempt.created_at)} · v{attempt.version} · {sources[attempt.source]} · {tests(attempt)}</option>
          {/each}
        </select>
      </label>
      <p>{sources[item.source]} · {dateTime(item.created_at)} · v{item.version} · {tests(item)}</p>
      {#if item.current}
        <p>Защита — {defense(item.current)}. Итог — {outcome(item.current)}.</p>
      {:else}<p class="admin-subtitle">Архивная попытка. Для решения выбери актуальную сдачу.</p>{/if}
      {#each item.evidence as evidence}<blockquote>{evidence.quote}</blockquote>{/each}
      {#if item.files}
        <label class="admin-field">Отправленные файлы<select bind:value={selectedFile}>
          {#each Object.keys(item.files) as name}<option value={name}>{name}</option>{/each}
        </select></label>
        <pre>{item.files[selectedFile]}</pre>
      {:else if item.code !== null}<h4>Код ученика</h4><pre>{item.code}</pre>
      {:else}<p class="admin-subtitle">Для этой попытки исходный код не сохранился.</p>{/if}
      <details><summary>Лог проверки</summary><pre>{item.log || 'Пустой лог'}</pre></details>
      {#if item.attempts.length > 1 && (item.files || item.code !== null)}
        <div class="bar">
          <label class="admin-field">Сравнить с попыткой
            <select bind:value={compareWith} onchange={() => { diff = null; }}>
              <option value="">Выбери попытку</option>
              {#each item.attempts.filter(attempt => attempt.id !== item.id) as attempt (attempt.id)}
                <option value={attempt.id}>{dateTime(attempt.created_at)} · v{attempt.version} · {tests(attempt)}</option>
              {/each}
            </select>
          </label>
          <Button variant="outline" disabled={busy || !compareWith} onclick={() => compare(item)}>Сравнить код</Button>
        </div>
        {#if diff !== null}<pre>{diff || 'Код одинаковый'}</pre>{/if}
      {/if}
      {#if item.can_recheck}
        <div><Button variant="outline" disabled={busy} onclick={() => replay(item)}>Перепроверить на сохранённых тестах</Button></div>
      {:else}<p class="admin-subtitle">Перепроверка доступна для сдач со снимком кода и тестов.</p>{/if}
      {#each item.rechecks as check (check.id)}
        <details><summary>Перепроверка · {dateTime(check.created_at)} · {check.actor_name} · {tests(check)}</summary><pre>{check.log}</pre></details>
      {/each}
    </div>
    {#if item.current}
      <form class="admin-panel card" onsubmit={submit}>
        <h3>Решение по попытке</h3>
        {#if !action}
          <div class="bar">
            {#if item.current.decision_id}
              <Button type="button" variant="outline" disabled={busy} onclick={() => { action = 'undo'; }}>Отменить решение</Button>
            {/if}
            {#if !item.current.decision_id || item.current.action === 'redefend'}
              <Button type="button" variant="outline" disabled={busy} onclick={() => { action = 'credit'; }}>Зачесть вручную</Button>
              <Button type="button" variant="outline" disabled={busy} onclick={() => { action = 'return'; }}>Вернуть на доработку</Button>
              {#if item.submission_id && item.status === 'passed' && !item.current.decision_id}
                <Button type="button" variant="outline" disabled={busy} onclick={() => { action = 'redefend'; }}>Повторная защита</Button>
              {/if}
            {/if}
          </div>
        {:else}
          <label class="admin-field">{action === 'return' || action === 'redefend' ? 'Комментарий ученику' : 'Основание решения'}
            <textarea required rows="3" maxlength="1500" bind:value={reason} disabled={busy}></textarea>
          </label>
          <div class="bar">
            <Button type="submit" disabled={busy || !reason.trim()}>{actions[action]}</Button>
            <Button type="button" variant="ghost" disabled={busy} onclick={() => { action = reason = ''; }}>Закрыть</Button>
          </div>
        {/if}
      </form>
    {/if}
    {#each item.decisions as event (event.id)}
      <div class="admin-panel card">
        <strong>{eventLabels[event.action]} · {event.actor_name} · {dateTime(event.created_at)}</strong>
        <p>{event.reason}</p>
      </div>
    {/each}
  {:else}
    <div class="bar">
      <label class="admin-field">Показать<select value={filter ?? defaultFilter} onchange={event => { filter = event.currentTarget.value; page = 1; }}>
        <option value="current">Актуальные проверки</option>
        <option value="waiting">Защиты и разборы</option>
        <option value="needs_review">Нужен разбор ({pending})</option>
        <option value="defense">Ждут защиты</option>
        <option value="returned">На доработке</option>
        <option value="credited">Зачтённые</option>
        <option value="all">Все версии</option>
      </select></label>
      <label class="admin-field">Поиск<input type="search" bind:value={query} oninput={() => { page = 1; }} placeholder={studentId ? 'Название или ID задачи' : 'Ученик или задача'} /></label>
    </div>
    {#if visible.length}
      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr>{#if !studentId}<th>Ученик</th>{/if}<th>Задача</th><th>Тесты</th><th>Защита</th><th>Итог</th><th>Попытки</th><th>Обновлено</th></tr></thead>
          <tbody>{#each visible as row (JSON.stringify([row.student_id, row.task_id, row.version]))}
            <tr>
              {#if !studentId}<td>{row.username}</td>{/if}
              <td><strong>{row.task_id}</strong><small>{row.title || ''} · v{row.version}</small></td>
              <td>{tests(row)}</td>
              <td>{defense(row)}</td>
              <td><span class="admin-badge" class:success={row.credited} class:warning={row.review_status === 'needs_review'}>{outcome(row)}</span></td>
              <td>{#if row.run_id}<Button variant="outline" size="sm" disabled={busy} onclick={() => perform(() => open(row.run_id!))}>Открыть · {row.attempts}</Button>{:else}{row.attempts}{/if}</td>
              <td>{row.last_run_at ? dateTime(row.last_run_at) : '—'}</td>
            </tr>
          {/each}</tbody>
        </table>
      </div>
      {#if pageCount > 1}
        <nav class="bar" aria-label="Страницы проверок">
          <Button variant="outline" disabled={page === 1} onclick={() => { page--; }}>Назад</Button>
          <span>{page} из {pageCount}</span>
          <Button variant="outline" disabled={page >= pageCount} onclick={() => { page++; }}>Далее</Button>
        </nav>
      {/if}
    {:else if !busy}<p class="admin-state">Проверок по этому фильтру нет.</p>{/if}
  {/if}
</section>

<style>
  .reviews, .card, .bar, .admin-field { min-width: 0; }
  .bar { display: flex; flex-wrap: wrap; align-items: end; gap: 12px; }
  .bar label { flex: 1 1 225px; }
  .card { display: grid; gap: 12px; }
  .card p, h2, h3, h4 { margin: 0; overflow-wrap: anywhere; }
  td small { display: block; max-width: 260px; color: var(--muted-foreground); overflow-wrap: anywhere; }
  table { min-width: 740px; }
  details, pre { min-width: 0; max-width: 100%; }
  pre { margin: 0; max-height: 430px; overflow: auto; padding: 14px; background: var(--muted); font-size: 13px; border-radius: 8px; }
  summary { cursor: pointer; font-weight: 500; }
  blockquote { margin: 0; padding-left: 12px; border-left: 2px solid var(--border); }
</style>
