<script lang="ts">
  import type { AgentBehavior } from '../api';
  let { policy = $bindable() }: { policy: AgentBehavior } = $props();
</script>

<label class="admin-field">Инструкции для агента
  <textarea rows="4" maxlength="4000" bind:value={policy.instructions}></textarea>
</label>
<label class="admin-toggle"><input type="checkbox" bind:checked={policy.require_read_approval} /> Запрашивать разрешение на чтение файлов</label>
<label class="admin-toggle"><input type="checkbox" bind:checked={policy.allow_edits} /> Разрешить предлагать правки</label>
<label class="admin-toggle"><input type="checkbox" bind:checked={policy.allow_skills} /> Разрешить skills проекта</label>
<label class="admin-toggle"><input type="checkbox" bind:checked={policy.allow_docs_mcp} /> Разрешить поиск в документации через MCP</label>
