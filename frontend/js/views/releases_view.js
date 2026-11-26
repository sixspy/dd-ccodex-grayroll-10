import { api } from "../api.js";
const { ref, onMounted } = Vue;
export const ReleasesView = {
  setup() {
    const official = ref([]); const shadows = ref([]); const warnings = ref([]);
    const form = ref({
      flag_id: 5, env_id: 3, kind: "percent", percent: 10, cohort_id: null,
      summary: "对齐跨环境 kind 后发布生产", use_shadow: false,
    });
    const err = ref(""); const msg = ref(""); const gate = ref(null);
    async function reload() {
      const res = await api("/api/releases");
      official.value = res.official || [];
      shadows.value = res.shadows || [];
      warnings.value = res.kind_warnings || [];
    }
    async function publish() {
      err.value = ""; msg.value = ""; gate.value = null;
      try {
        const body = { ...form.value, cohort_id: form.value.cohort_id || null };
        const res = await api("/api/releases/publish", { method: "POST", body: JSON.stringify(body) });
        msg.value = `已提交：${res.mode} v${res.version || ""}`;
        gate.value = { releasable: res.releasable, kind_mixed: res.kind_mixed, kind_consistent: res.kind_consistent };
        await reload();
      } catch (e) { err.value = e.message || String(e); }
    }
    async function promote(id) {
      err.value = "";
      try { await api(`/api/releases/shadow/${id}/promote`, { method: "POST", body: "{}" }); await reload(); }
      catch (e) { err.value = e.message || String(e); }
    }
    onMounted(reload);
    return { official, shadows, warnings, form, err, msg, gate, publish, promote, reload };
  },
  template: `
  <div class="grid">
    <div class="panel span-5">
      <h2>发布生效</h2>
      <p class="hint">默认甲路径：同事务写正式配置并升版本。勾选影子则走乙路径。重新发布可把分裂的 kind 修齐，发布响应会回带实时放行裁决。</p>
      <div class="field"><label>开关ID</label><input type="number" v-model.number="form.flag_id" /></div>
      <div class="field"><label>环境ID</label><input type="number" v-model.number="form.env_id" /></div>
      <div class="field"><label>类型</label>
        <select v-model="form.kind"><option>percent</option><option>cohort</option><option>percent_and_cohort</option></select>
      </div>
      <div class="field"><label>比例</label><input type="number" v-model.number="form.percent" /></div>
      <div class="field"><label>说明</label><textarea v-model="form.summary" rows="2"></textarea></div>
      <div class="field"><label><input type="checkbox" v-model="form.use_shadow" /> 使用影子草案</label></div>
      <button class="btn" @click="publish">提交发布</button>
      <p class="muted" v-if="msg" style="color:var(--ok)">{{ msg }}</p>
      <div v-if="gate" style="margin:0.4rem 0">
        <span class="pill" :class="gate.releasable ? 'ok' : 'danger'">
          {{ gate.releasable ? 'kind 已一致 · 对比可放行' : (gate.kind_mixed ? 'kind 仍混用 · 对比不可放行' : '暂不可放行') }}
        </span>
      </div>
      <div class="err" v-if="err">{{ err }}</div>

      <h2 style="margin-top:1rem">跨环境 kind 混用告警</h2>
      <div v-if="!warnings.length" class="muted">无混用开关。</div>
      <div v-for="w in warnings" :key="w.flag_id" class="gate-box blocked">
        <span class="pill danger">不可放行</span>
        <strong style="margin-left:0.4rem">{{ w.flag_key }}</strong>
        <div class="muted" style="margin-top:0.2rem">{{ (w.kinds||[]).join(" / ") }}</div>
      </div>
    </div>
    <div class="panel span-7">
      <h2>正式发布</h2>
      <table><thead><tr><th>开关</th><th>环境</th><th>版本</th><th>说明</th></tr></thead>
      <tbody>
        <tr v-for="r in official" :key="r.id">
          <td>{{ r.flag_key }}</td><td>{{ r.env_code }}</td><td>v{{ r.version }}</td><td>{{ r.summary }}</td>
        </tr>
      </tbody></table>
      <h2 style="margin-top:1rem">影子发布</h2>
      <table><thead><tr><th>ID</th><th>开关</th><th>状态</th><th></th></tr></thead>
      <tbody>
        <tr v-for="s in shadows" :key="'s'+s.id">
          <td>{{ s.id }}</td><td>{{ s.flag_id }}</td><td>{{ s.status }}</td>
          <td><button class="btn secondary" v-if="s.status==='open'" @click="promote(s.id)">升正</button></td>
        </tr>
      </tbody></table>
    </div>
  </div>`
};
