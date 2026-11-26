import { api } from "../api.js";
const { ref, onMounted } = Vue;
export const EnvsView = {
  setup() {
    const items = ref([]);
    const warnings = ref([]);
    const err = ref("");
    async function reload() {
      err.value = "";
      try {
        const res = await api("/api/envs");
        items.value = res.items || [];
        warnings.value = res.kind_warnings || [];
      } catch (e) { err.value = e.message || String(e); }
    }
    onMounted(reload);
    return { items, warnings, err, reload };
  },
  template: `
  <div class="grid">
    <div class="panel span-7">
      <h2>环境目录</h2>
      <p class="hint">风险等级越高越敏感；每个环境列出正式规则在用的 kind，便于肉眼核对跨风险级分裂。</p>
      <div class="err" v-if="err">{{ err }}</div>
      <table>
        <thead><tr><th>代码</th><th>名称</th><th>风险等级</th><th>正式规则数</th><th>在用 kind</th></tr></thead>
        <tbody>
          <tr v-for="it in items" :key="it.id">
            <td>{{ it.code }}</td>
            <td>{{ it.title }}</td>
            <td><span class="pill" :class="it.risk_level>=3 ? 'danger' : (it.risk_level===2 ? 'warn' : '')">r{{ it.risk_level }}</span></td>
            <td>{{ it.official_rule_count }}</td>
            <td>
              <span v-for="k in (it.kinds_in_use||[])" :key="k" class="pill" style="margin-right:0.3rem">{{ k }}</span>
              <span v-if="!(it.kinds_in_use||[]).length" class="muted">—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel span-5">
      <h2>跨风险 kind 混用告警</h2>
      <p class="hint">环境服务 /api/envs 与 /api/envs/kind-overview 实时联查规则 kind 汇总。</p>
      <div v-if="!warnings.length" class="gate-box passed">
        <span class="pill ok">无混用</span>
        <span class="muted" style="margin-left:0.5rem">所有多环境正式规则的 kind 均一致</span>
      </div>
      <div v-for="w in warnings" :key="w.flag_id" class="gate-box blocked">
        <div><span class="pill danger">不可放行</span>
          <strong style="margin-left:0.4rem">{{ w.flag_key }}</strong> <span class="muted">#{{ w.flag_id }}</span>
        </div>
        <div class="muted" style="margin:0.3rem 0">kinds：{{ (w.kinds||[]).join(" / ") }}</div>
        <div v-for="(c,i) in w.conflicts" :key="i" class="err" style="margin:0.1rem 0">
          {{ c.env_a }}={{ c.kind_a }} ≠ {{ c.env_b }}={{ c.kind_b }}
        </div>
      </div>
      <button class="btn secondary" style="margin-top:0.6rem" @click="reload">刷新</button>
    </div>
  </div>`
};
