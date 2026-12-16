<script lang="ts">
  import { onMount } from 'svelte';
  import { request } from '../api';
  import Button from '../lib/components/ui/button/Button.svelte';
  import { dateTime } from '../lib/format';

  type Room = {
    id: string; created_by: string; title: string; username: string | null; task_id: string;
    active: number; connections: number; expires_at: string | null;
    history: { id: number; saved_at: string; room: string }[];
  };
  let rooms = $state<Room[]>([]);
  let error = $state('');
  let disabled = $state(false);
  let busy = $state(false);
  let task = $state('');
  let label = $state('');
  let ends = $state('');
  let deadline = $derived(ends ? new Date(ends).toISOString() : null);
  function active(room: Room) {
    return !!room.active && (!room.expires_at || Date.parse(room.expires_at) > Date.now());
  }
  async function load(path = '', body?: object) {
    if (busy) return;
    busy = true;
    error = '';
    try {
      if (path) {
        await request('POST', path, body);
        task = label = ends = '';
      }
      rooms = await request<Room[]>('GET', '/admin/rooms');
    } catch (e) {
      if ((e as {status?: number}).status === 404 && !path) disabled = true;
      else error = (e as Error).message;
    } finally { busy = false; }
  }
  onMount(() => {void load();});
</script>
<section class="admin-stack">
  {#if error}<p class="admin-notice error" role="alert">{error}</p>{/if}
  {#if disabled}<p class="admin-state">Совместная работа выключена на сервере.</p>
  {:else}
    <div class="admin-section-head"><h2>Приглашения в IDE</h2><Button variant="outline" onclick={()=>load()} disabled={busy}>Обновить</Button></div>
    <form class="admin-panel admin-stack" onsubmit={event=>{
      event.preventDefault();
      void load('/collab/share',{task_id:task,title:label,expires_at:deadline});
    }}>
      <div class="room-fields">
        <label class="admin-field">ID задачи<input required bind:value={task} placeholder="CHAT01" /></label>
        <label class="admin-field">Название<input maxlength="120" bind:value={label} /></label>
        <label class="admin-field">Срок новой ссылки<input type="datetime-local" bind:value={ends} /></label>
      </div>
      <div><Button type="submit" disabled={busy || !task.trim()}>Создать комнату</Button></div>
    </form>
    {#each rooms as room (room.id)}
      <article class="admin-panel admin-stack">
        <div class="admin-section-head">
          <div><h3>{room.title || room.task_id}</h3>
            <p class="admin-subtitle">{room.task_id} · {room.username || room.created_by} · открытых соединений {room.connections}</p>
          </div>
          <span class="admin-badge" class:success={active(room)}>{active(room) ? room.expires_at ? 'До ' + dateTime(room.expires_at) : 'Бессрочно' : 'Вход закрыт'}</span>
        </div>
        <div class="admin-actions">
          {#if active(room)}
            <a href={'/ide/room/' + room.id} target="_blank" rel="noreferrer">Открыть приглашение</a>
            <Button variant="outline" disabled={busy} onclick={()=>{ if (confirm('Завершить подключения и закрыть приглашение?')) void load('/collab/share/'+room.id+'/close'); }}>Закрыть комнату</Button>
          {/if}
          <Button variant="outline" disabled={busy || !!room.connections} onclick={()=>{
            if (confirm('Перевыпустить ссылку со сроком ' + (deadline ? dateTime(deadline) : 'без ограничения') + '? Старая ссылка закроется.')) {
              void load('/admin/rooms/'+room.id+'/renew' + (deadline ? '?expires_at='+encodeURIComponent(deadline) : ''));
            }
          }}>Новая ссылка</Button>
        </div>
        {#if room.history.length}
          <details><summary>Предыдущие черновики · {room.history.length}</summary>
            {#each room.history as saved}
              <div class="admin-section-head">
                <span>{saved.room.split(':').at(-1)} · {dateTime(saved.saved_at)}</span>
                <Button size="sm" variant="outline" disabled={busy || !!room.connections} onclick={()=>{
                  if (confirm('Вернуть черновик? Текущий текст сохранится в истории.')) void load('/admin/rooms/'+room.id+'/restore/'+saved.id);
                }}>Восстановить</Button>
              </div>
            {/each}
          </details>
        {/if}
      </article>
    {:else}{#if !busy}<p class="admin-state">Пока нет приглашений.</p>{/if}{/each}
  {/if}
</section>
<style>
  .room-fields {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(185px,100%),1fr));gap:14px;}
  .room-fields label {min-width:0;}
  a {color:var(--primary);text-decoration:underline;}
  details > div {margin-top:12px;}
</style>
