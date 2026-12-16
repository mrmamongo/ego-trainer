<script lang="ts">
  import { onMount } from 'svelte';
  import { request } from '../api';
  import { dateTime } from '../lib/format';
  import Button from '../lib/components/ui/button/Button.svelte';

  let { compact = false, go, showAccount, showQueue }: {
    compact?: boolean; go: (section: 'models') => void;
    showAccount: (id:string,username:string,role:string) => void; showQueue: () => void;
  } = $props();
  let showKeys = $state(false);
  const keyStates: Record<string,string> = {
    failed:'Не удалось отозвать', pending:'Ожидает отзыва', unconfigured:'Шлюз отключён',
  };
  type Report = {
    image: string | null; versions: string[]; extension: {version:string;sha256:string;published_at:string} | null;
    revocations: {username:string;user_id:string;status:string;role:string}[]; waiting:number; valid:boolean;
    supports_policy:boolean; gateway:boolean; gateway_status?:string; collab:boolean; last_inference:string | null;
    releases: {id:number;name:string;previous_image:string;image:string;projects:string[];vsix:string|null;state:string;created_at:string}[];
  };
  let report = $state<Report>();
  let error = $state('');
  let busy = $state(false);
  let probes = $state<string[]>([]);
  const gatewayLabels: Record<string, string> = {
    unconfigured: 'не настроен', available: 'API управления доступен', denied: 'доступ запрещён',
    timeout: 'нет ответа за 2 с', unavailable: 'API управления недоступен',
    invalid_response: 'неожиданный ответ API',
  };
  const gatewayLabel = $derived(gatewayLabels[report?.gateway_status ?? ''] ??
    (report?.gateway ? 'настроен, связь не проверена' : 'не настроен'));
  const states: Record<string,string> = {
    running:'Выполняется', published:'Опубликовано', rolled_back:'Выполнен откат',
    failed:'Ошибка', interrupted:'Прервано',
  };
  async function load() {
    busy = true; error = '';
    try {
      report = await request<Report>('GET','/admin/operations');
      if (!compact) {
        probes = await Promise.all(['/health','/.well-known/ego','/auth/providers','/extension/latest'].map(async path=>{
          try {
            const r = await fetch(path,{cache:'no-store',redirect:'error',signal:AbortSignal.timeout(8000)});
            if (r.ok) await r.json();
            return path + ' · HTTP ' + r.status;
          } catch { return path + ' · ошибка подключения или формата'; }
        }));
      }
    } catch (e) { error = (e as Error).message; }
    finally { busy = false; }
  }
  onMount(()=>{void load();});
</script>
{#if report}
  <section class="admin-panel admin-stack">
    <div class="admin-section-head"><h2>{compact ? 'Требуют внимания' : 'Диагностика'}</h2>
      <Button size="sm" variant="outline" disabled={busy} onclick={load}>Проверить снова</Button>
    </div>
    <div class="admin-actions">
      <Button variant="outline" onclick={showQueue}>Защиты и разборы · {report.waiting}</Button>
      <Button variant="outline" disabled={!report.revocations.length} aria-expanded={showKeys} onclick={()=>showKeys=!showKeys}>Отзыв ключей · {report.revocations.length}</Button>
      <Button variant="outline" onclick={()=>go('models')}>Bifrost · {gatewayLabel}</Button>
    </div>
    {#if showKeys}
      <div class="admin-actions">
        {#each report.revocations as row}
          <Button variant="outline" onclick={()=>showAccount(row.user_id,row.username,row.role)}>{row.username} · {keyStates[row.status]}</Button>
        {/each}
      </div>
    {/if}
    {#if !compact}
      <dl>
        <dt>Образ сервера</dt><dd>{report.image || 'Метка образа не передана'}</dd>
        <dt>Расширение</dt><dd>{report.extension ? report.extension.version + ' · ' + dateTime(report.extension.published_at) : 'Ещё не опубликовано'}</dd>
        <dt>SHA-256</dt><dd>{report.valid ? 'Проверен' : 'Требуется проверка'} · {report.extension?.sha256 || '—'}</dd>
        <dt>Сохранённые VSIX</dt><dd>{report.versions.join(', ') || '—'}</dd>
        <dt>Профили Pi</dt><dd>{report.supports_policy ? 'Поддерживаются' : 'Нужна версия 0.2.18 или новее'}</dd>
        <dt>Подключение Bifrost</dt>
        <dd>{#if report.gateway}
          Проверяем доступ к управлению ключами. Ответ модели можно проверить в реестре.
        {:else}
          На сервере не задан EGO_VIBE. Для персональных ключей Pi нужен шлюз. Тьютор может работать напрямую.
        {/if}</dd>
        <dt>Комнаты IDE</dt><dd>{report.collab ? 'Включены' : 'Выключены'}</dd>
        <dt>Последний ответ тьютора</dt><dd>{report.last_inference ? dateTime(report.last_inference) : 'Нет данных'}</dd>
      </dl>
      <div class="admin-actions">{#each probes as probe}<span class="admin-badge">{probe}</span>{/each}</div>
      <h3>Выпуски сервиса</h3>
      {#each report.releases as release (release.id)}
        <details>
          <summary>{release.name} · {states[release.state] || release.state} · {release.created_at} UTC</summary>
          <p>Образ — {release.previous_image} → {release.image}</p>
          {#if release.vsix}<p>Расширение — {release.vsix}</p>{/if}
          {#if release.projects.length}<p>Материалы — {release.projects.join(', ')}</p>{/if}
        </details>
      {:else}<p class="admin-subtitle">Здесь появятся запуски обновлённого release.py.</p>{/each}
    {/if}
  </section>
{/if}
{#if error && !compact}<p class="admin-notice error" role="alert">{error}</p><Button onclick={load}>Повторить</Button>{/if}
<style>
  dl { display:grid;grid-template-columns:minmax(90px,1fr) minmax(0,3fr);gap:10px;margin:0; }
  dt { color:var(--muted-foreground); }
  dd { margin:0;overflow-wrap:anywhere; }
</style>
