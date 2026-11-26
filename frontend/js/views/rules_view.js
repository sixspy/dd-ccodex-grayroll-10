import { api } from "../api.js";
const { ref, onMounted } = Vue;
export const RulesView = {
  setup() {
    const official = ref([]); const shadows = ref([]); const kindReports = ref([]);
    const form = ref({ flag_id: 3, env_id: 2, kind: "percent", percent: 10, cohort_id: null });
    const err = ref(""); const msg = ref("");
    async function reload() {
      const res = await api("/api/rules");
      official.value = res.official || [];
      shadows.value = res.shadows || [];
      kindReports.value = res.kind_reports || [];
    }
    async function shadowBind() {
      err.value = ""; msg.value = "";
      try {
        const body = { ...form.value, cohort_id: form.value.cohort_id || null };
        await api("/api/rules/shadow-bind", { method: "POST", body: JSON.stringify(body) });
        msg.value = "影子绑定已写入"; await reload();
      } catch (e) { err.value = e.message || String(e); }
    }
    async function promote(id) {
      err.value = "";
      try { await api(`/api/rules/shadow/${id}/promote`, { method: "POST", body: "{}" }); await reload(); }
      catch (e) { err.value = e.message || String(e); }
    }
    onMounted(reload);
    return { official, shadows, kindReports, form, err, msg, shadowBind, promote, reload };
  },
  template: `
  <div class="grid">
    <div class="panel span-5">
      <h2>影子绑定（乙）</h2>
      <p class="hint">只写影子草案，正式规则升正前零改。注意：对比放行标记这个切口只走甲路径，与此处乙路径不混用。</p>
      <div class="field"><label>开关ID</label><input type="number" v-model.number="form.flag_id" /></div>
      <div class="field"><label>环境ID</label><input type="number" v-model.number="form.env_id" /></div>
      <div class="field"><label>类型</label>
        <select v-model="form.kind"><option>percent</option><option>cohort</option><option>percent_and_cohort</option></select>
      </div>
      <div class="field"><label>比例</label><input type="number" v-model.number="form.percent" /></div>
      <button class="btn" @click="shadowBind">写入影子</button>
      <p class="muted" v-if="msg" style="color:var(--ok)">{{ msg }}</p>
      <div class="err" v-if="err">{{ err }}</div>

      <h2 style="margin-top:1.1rem">跨环境 kind 一致性</h2>
      <div v-if="!kindReports.length" class="muted">暂无正式规则。</div>
      <div v-for="r in kindReports" :key="r.flag_id" class="gate-box" :class="r.kind_mixed ? 'blocked' : 'passed'">
        <div style="display:flex;gap:0.4rem;align-items:center;flex-wrap:wrap">
          <span class="pill" :class="r.kind_mixed ? 'danger' : 'ok'">
            {{ r.kind_mixed ? '混用 · 不可放行' : '一致 · 可放行' }}
          </span>
          <strong>flag #{{ r.flag_id }}</strong>
          <span class="muted">{{ (r.kinds||[]).join(' / ') || '（无）' }}</span>
        </div>
        <div v-for="(c,i) in (r.conflicts||[])" :key="i" class="err" style="margin:0.15rem 0">
          {{ c.env_a }}={{ c.kind_a }} ≠ {{ c.env_b }}={{ c.kind_b }}
        </div>
      </div>
    </div>
    <div class="panel span-7">
      <h2>正式规则（回标 kind 一致性）</h2>
      <table><thead><tr><th>开关</th><th>环境</th><th>risk</th><th>类型</th><th>%</th><th>版本</th><th>裁决</th></tr></thead>
      <tbody>
        <tr v-for="r in official" :key="r.id" :class="{ 'row-blocked': r.kind_mixed }">
          <td>{{ r.flag_key }}</td><td>{{ r.env_code }}</td><td>{{ r.risk_level }}</td>
          <td :class="r.kind_mixed ? 'kind-bad' : 'kind-ok'">{{ r.kind }}</td>
          <td>{{ r.percent }}</td><td>v{{ r.version }}</td>
          <td><span class="pill" :class="r.releasable ? 'ok' : 'danger'">{{ r.releasable ? '可放行' : '混用拦截' }}</span></td>
        </tr>
      </tbody></table>
      <h2 style="margin-top:1rem">影子草案</h2>
      <table><thead><tr><th>ID</th><th>开关</th><th>环境</th><th>状态</th><th></th></tr></thead>
      <tbody>
        <tr v-for="s in shadows" :key="s.id">
          <td>{{ s.id }}</td><td>{{ s.flag_id }}</td><td>{{ s.env_id }}</td><td>{{ s.status }}</td>
          <td><button class="btn secondary" v-if="s.status==='open'" @click="promote(s.id)">升正</button></td>
        </tr>
      </tbody></table>
    </div>
  </div>`
};
