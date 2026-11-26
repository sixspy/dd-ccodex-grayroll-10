import { api } from "../api.js";
const { ref, onMounted } = Vue;

export const CompareView = {
  setup() {
    const flagId = ref(5);
    const envId = ref(3);
    const summary = ref("矩阵跨风险级 kind 已核对，申请对比放行");
    const detail = ref(null);
    const matrix = ref(null);
    const gate = ref(null);
    const gateMsg = ref("");
    const err = ref("");
    const writing = ref(false);

    async function reloadGate() {
      try { gate.value = await api(`/api/compare/gate?flag_id=${flagId.value}`); }
      catch (e) { gate.value = null; }
    }
    async function reload() {
      err.value = "";
      try {
        detail.value = await api(`/api/compare/flag/${flagId.value}/env/${envId.value}`);
        matrix.value = await api("/api/compare/matrix");
        await reloadGate();
      } catch (e) { err.value = e.message || String(e); }
    }
    async function writeGate() {
      // 甲路径：混用会被后端 400 拒绝且正式标记零增；这里只如实呈现，不做前端放行
      err.value = ""; gateMsg.value = ""; writing.value = true;
      try {
        const res = await api("/api/compare/gate", {
          method: "POST",
          body: JSON.stringify({ flag_id: Number(flagId.value), summary: summary.value }),
        });
        gateMsg.value = `已写入正式放行标记 #${res.mark_id}（${res.path}路径），kind=${res.kind}`;
        await Promise.all([reloadGate(), reload()]);
      } catch (e) {
        err.value = "放行写口拒绝：" + (e.message || String(e));
        await reloadGate();
      } finally { writing.value = false; }
    }
    function verdictPill(row) {
      if (!row) return "";
      if (row.kind_mixed) return "pill danger";
      if (!row.releasable && row.reason === "no_official_rule") return "pill warn";
      return row.releasable ? "pill ok" : "pill danger";
    }
    function verdictText(row) {
      if (!row) return "";
      if (row.kind_mixed) return "kind 混用 · 不可放行";
      if (row.reason === "no_official_rule") return "无正式规则";
      return row.releasable ? "kind 一致 · 可放行" : "不可放行";
    }
    onMounted(reload);
    return {
      flagId, envId, summary, detail, matrix, gate, gateMsg, err, writing,
      reload, writeGate, verdictPill, verdictText,
    };
  },
  template: `
  <div class="grid">
    <div class="panel span-12">
      <h2>跨风险级 kind 一致性与对比放行（grayroll-10 · 甲路径）</h2>
      <p class="hint">同一开关在 dev/staging/prod 的正式规则 kind 必须一致；混用即不可放行，放行写口拒写正式标记。标记有效性实时联查 flag_rules.kind。</p>
      <div style="display:flex;gap:0.8rem;flex-wrap:wrap;align-items:flex-end">
        <div class="field" style="margin-bottom:0"><label>开关ID</label><input type="number" v-model.number="flagId" style="width:110px" /></div>
        <div class="field" style="margin-bottom:0;flex:1;min-width:240px"><label>放行说明</label><input v-model="summary" /></div>
        <button class="btn" :disabled="writing" @click="writeGate">{{ writing ? "写入中…" : "写入对比放行标记（甲）" }}</button>
        <button class="btn secondary" @click="reloadGate">刷新裁决</button>
      </div>
      <p class="muted" v-if="gateMsg" style="color:var(--ok)">{{ gateMsg }}</p>
      <div class="err" v-if="err">{{ err }}</div>

      <div v-if="gate" class="gate-box" :class="gate.releasable ? 'passed' : 'blocked'">
        <div style="display:flex;gap:0.6rem;align-items:center;flex-wrap:wrap">
          <span :class="gate.releasable ? 'pill ok' : 'pill danger'">
            {{ gate.releasable ? "可放行" : "不可放行" }}
          </span>
          <strong>flag #{{ gate.flag_id }}</strong>
          <span class="muted">裁决原因：{{ gate.reason }}</span>
          <span class="muted">kinds：{{ (gate.kinds || []).join(" / ") || "（无）" }}</span>
          <span class="pill" :class="gate.mark_valid ? 'ok' : 'warn'">
            {{ gate.latest_mark ? (gate.mark_valid ? "放行标记联查有效" : "旧标记已失效（kind 漂移）") : "无正式放行标记" }}
          </span>
          <span class="pill warn" v-if="gate.kind_mixed">未裁决混用 · adjudicated=false</span>
        </div>
        <div v-if="gate.kind_conflicts && gate.kind_conflicts.length" style="margin-top:0.5rem">
          <div v-for="(c,i) in gate.kind_conflicts" :key="i" class="err" style="margin:0.15rem 0">
            冲突：{{ c.env_a }}(risk {{ c.risk_a }})=<span class="kind-bad">{{ c.kind_a }}</span>
            ≠ {{ c.env_b }}(risk {{ c.risk_b }})=<span class="kind-bad">{{ c.kind_b }}</span>
          </div>
        </div>
        <div v-if="gate.marks && gate.marks.length" style="margin-top:0.5rem">
          <span class="muted">最近正式标记：</span>
          <span v-for="m in gate.marks.slice(0,5)" :key="m.id" class="pill" style="margin-right:0.35rem">
            #{{ m.id }} {{ m.verdict }} kind={{ m.kind }} by {{ m.created_by }}
          </span>
        </div>
      </div>
    </div>

    <div class="panel span-12">
      <h2>环境矩阵（含 kind 裁决）</h2>
      <div v-if="matrix">
        <table>
          <thead>
            <tr>
              <th>开关</th><th v-for="e in matrix.envs" :key="e.id">{{ e.code }}<span class="muted"> (r{{ e.risk_level }})</span></th>
              <th>kind 裁决</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in matrix.matrix" :key="row.flag_id" :class="{ 'row-blocked': row.kind_mixed }">
              <td>{{ row.flag_key }}<span class="muted"> #{{ row.flag_id }}</span></td>
              <td v-for="c in row.cells" :key="c.env_id">
                <span v-if="c.has_rule">
                  <span :class="row.kind_mixed ? 'kind-bad' : 'kind-ok'">{{ c.kind }}</span>
                  <span class="muted"> · {{ c.percent }}% v{{ c.version }}</span>
                </span>
                <span v-else class="matrix-empty">—</span>
              </td>
              <td><span :class="verdictPill(row)">{{ verdictText(row) }}</span></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="panel span-5">
      <h2>正式 vs 影子（单环境）</h2>
      <div class="field"><label>开关ID</label><input type="number" v-model.number="flagId" /></div>
      <div class="field"><label>环境ID</label><input type="number" v-model.number="envId" /></div>
      <button class="btn secondary" @click="reload">对比详情</button>
      <div class="err" v-if="err">{{ err }}</div>
      <pre v-if="detail" style="margin-top:0.8rem;max-height:420px;overflow:auto">{{ detail }}</pre>
    </div>
    <div class="panel span-7">
      <h2>说明</h2>
      <p class="hint">
        本切口只走甲路径：混用 -> 不放行、不写任何正式放行标记，也不写影子放行草案；
        修齐 kind 后写口才落一条正式标记。并发双请求决斗 duel_compare_kind_gate 时败方 409、
        只在 /api/locks/contention 留争用痕，正式标记零增量。
      </p>
      <p class="muted">放行标记不单独作为依据：每次读取都用 flag_rules 的实时 kind 联查，规则 kind 漂移后旧标记立即失效。</p>
    </div>
  </div>`
};
