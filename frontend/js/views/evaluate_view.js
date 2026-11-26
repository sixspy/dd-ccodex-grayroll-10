import { api } from "../api.js";
const { ref, onMounted } = Vue;
export const EvaluateView = {
  setup() {
    const form = ref({ flag_key: "notify.batch_push", env_code: "prod", subject_key: "u-1001" });
    const crossForm = ref({ flag_key: "notify.batch_push", subject_key: "u-1001" });
    const result = ref(null);
    const cross = ref(null);
    const board = ref(null);
    const err = ref("");
    const crossErr = ref("");
    async function reloadBoard() { board.value = await api("/api/evaluate/board"); }
    async function run() {
      err.value = ""; result.value = null;
      try { result.value = await api("/api/evaluate", { method: "POST", body: JSON.stringify(form.value) }); }
      catch (e) { err.value = e.message || String(e); }
    }
    async function runCross() {
      crossErr.value = ""; cross.value = null;
      try { cross.value = await api("/api/evaluate/cross-env", { method: "POST", body: JSON.stringify(crossForm.value) }); }
      catch (e) { crossErr.value = e.message || String(e); }
    }
    onMounted(reloadBoard);
    return { form, crossForm, result, cross, board, err, crossErr, run, runCross, reloadBoard };
  },
  template: `
  <div class="grid">
    <div class="panel span-5">
      <h2>在线求值</h2>
      <div class="field"><label>开关键</label><input v-model="form.flag_key" /></div>
      <div class="field"><label>环境</label>
        <select v-model="form.env_code"><option>dev</option><option>staging</option><option>prod</option></select>
      </div>
      <div class="field"><label>主体键</label><input v-model="form.subject_key" /></div>
      <button class="btn" @click="run">求值</button>
      <div class="err" v-if="err">{{ err }}</div>
      <div v-if="result" style="margin-top:0.7rem">
        <div style="display:flex;gap:0.4rem;flex-wrap:wrap;margin-bottom:0.4rem">
          <span class="pill" :class="result.enabled ? 'ok' : 'warn'">enabled={{ result.enabled }}</span>
          <span class="pill" :class="result.kind_consistent === true ? 'ok' : (result.kind_consistent === false ? 'danger' : 'warn')">
            {{ result.kind_consistent === true ? '跨环境 kind 一致' : (result.kind_consistent === false ? '跨环境 kind 混用' : '无跨环境裁决') }}
          </span>
          <span class="pill" :class="result.releasable ? 'ok' : 'danger'">
            {{ result.releasable ? '可放行' : '不可放行' }}
          </span>
          <span class="pill warn" v-if="!result.adjudicated">未裁决</span>
        </div>
        <pre style="margin-top:0.4rem;max-height:360px;overflow:auto">{{ result }}</pre>
      </div>
    </div>

    <div class="panel span-7">
      <h2>跨环境求值对照（查分裂）</h2>
      <p class="hint">同一主体在各风险级正式规则下的命中结果；kind 混用时必须显式判不一致，不得当成双环境一致。</p>
      <div style="display:flex;gap:0.6rem;align-items:flex-end;flex-wrap:wrap">
        <div class="field" style="margin-bottom:0;flex:1;min-width:200px"><label>开关键</label><input v-model="crossForm.flag_key" /></div>
        <div class="field" style="margin-bottom:0;flex:1;min-width:160px"><label>主体键</label><input v-model="crossForm.subject_key" /></div>
        <button class="btn secondary" @click="runCross">跨环境求值</button>
      </div>
      <div class="err" v-if="crossErr">{{ crossErr }}</div>
      <div v-if="cross" style="margin-top:0.7rem">
        <div style="display:flex;gap:0.4rem;flex-wrap:wrap;margin-bottom:0.5rem">
          <span class="pill" :class="cross.kind_consistent ? 'ok' : 'danger'">
            {{ cross.kind_consistent ? 'kind 一致' : 'kind 混用 · 求值分裂' }}
          </span>
          <span class="pill" :class="cross.releasable ? 'ok' : 'danger'">{{ cross.releasable ? '可放行' : '不可放行' }}</span>
          <span class="pill warn" v-if="cross.split_enabled">同主体命中结果在环境间不同</span>
        </div>
        <table>
          <thead><tr><th>环境</th><th>risk</th><th>kind</th><th>enabled</th><th>明细</th></tr></thead>
          <tbody>
            <tr v-for="e in cross.envs" :key="e.env_id">
              <td>{{ e.env_code }}</td><td>{{ e.risk_level }}</td>
              <td :class="cross.kind_mixed ? 'kind-bad' : 'kind-ok'">{{ e.kind }}</td>
              <td>{{ e.enabled }}</td>
              <td class="muted">pHit={{ e.percent_hit }} cHit={{ e.cohort_hit }} v{{ e.version }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <h2 style="margin-top:1.1rem">正式规则板</h2>
      <div v-if="board && board.kind_warnings && board.kind_warnings.length" class="gate-box blocked">
        <div v-for="w in board.kind_warnings" :key="w.flag_id" class="err" style="margin:0.15rem 0">
          ⚠ {{ w.flag_key }} kind 混用（{{ (w.kinds||[]).join(' / ') }}），求值不得判一致
        </div>
      </div>
      <table v-if="board">
        <thead><tr><th>开关</th><th>环境</th><th>risk</th><th>类型</th><th>%</th><th>版本</th></tr></thead>
        <tbody>
          <tr v-for="(r,i) in board.rules" :key="i">
            <td>{{ r.flag_key }}</td><td>{{ r.env_code }}</td><td>{{ r.risk_level }}</td>
            <td>{{ r.kind }}</td><td>{{ r.percent }}</td><td>v{{ r.version }}</td>
          </tr>
        </tbody>
      </table>
      <button class="btn secondary" style="margin-top:0.7rem" @click="reloadBoard">刷新</button>
    </div>
  </div>`
};
