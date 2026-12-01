window.OASamples = {
  props: ["refreshKey"],
  data() { return { rows: [], recon: null, err: "", loading: false, filter: "" }; },
  computed: {
    filtered() {
      const q = this.filter.trim().toLowerCase();
      if (!q) return this.rows;
      return this.rows.filter((r) => JSON.stringify(r).toLowerCase().includes(q));
    }
  },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      try {
        this.rows = await OAApi.samples();
        try { this.recon = await OAApi.sealReconcile(); } catch (e) { this.recon = null; }
        this.err = "";
      }
      catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    rowClass(row) {
      const s = row.status;
      if (s === "sealed" || s === "locked" || s === "posted" || s === "released") return "row-ok";
      if (s === "draft" || s === "open" || s === "running") return "row-warn";
      if (s === "rejected" || s === "voided") return "row-bad";
      return "";
    },
    lotClosed(row) {
      return row.lot_status === "closed" || row.lot_status === "released";
    },
    sealHint(row) {
      if (this.lotClosed(row)) return "闭批矿批，封样已拦";
      if (row.status !== "draft") return "仅草稿样可封样";
      return "";
    }
  },
  template: `
  <div class="view-samples">
    <div class="view-head">
      <h2 class="section-title">封样台账</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="msg err" v-if="recon && !recon.reconciled">⚠ 账实漂移：闭批封样 {{ recon.closed_lot_seal_drift }} 条，须复核拦封</div>
    <p class="hint" v-else-if="recon">账实对账：成功封样 {{ recon.sealed_ok }} · 拦封 {{ recon.blocked }} · 争用败阵留痕 {{ recon.duel_lost }}</p>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>lot_code</th><th>lot_status</th><th>status</th><th>weight_kg</th><th>sealed_at</th><th>闭批拦封</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td><td>{{ row.lot_code }}</td><td>{{ row.lot_status }}</td><td>{{ row.status }}</td><td>{{ row.weight_kg }}</td><td>{{ row.sealed_at }}</td>
            <td><span class="badge" :class="{'stub': lotClosed(row)}" v-if="sealHint(row)">{{ sealHint(row) }}</span></td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 接口 /api/samples</p>
    </div>
    <section class="panel help">
      <h3>业务提示</h3>
      <p>矿批取样后须先封样冻结，才能出具正式品位证并回写交割吨位。</p>
      <p>闭批（closed）矿批不得再封样：整笔拒写回滚，正式封样票零增。</p>
      <p>扣湿锁定后方可交割；交割回写后方可发运放行。</p>
    </section>
  </div>`
};
