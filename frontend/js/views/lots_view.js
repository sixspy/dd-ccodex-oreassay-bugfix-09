window.OALots = {
  props: ["refreshKey"],
  data() { return { rows: [], err: "", loading: false, filter: "" }; },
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
      try { this.rows = await OAApi.lots(); this.err = ""; }
      catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    rowClass(row) {
      const s = row.status;
      if (s === "sealed" || s === "locked" || s === "posted" || s === "released") return "row-ok";
      if (s === "draft" || s === "open" || s === "running") return "row-warn";
      if (s === "rejected" || s === "voided" || s === "closed") return "row-bad";
      return "";
    },
    lotBadge(row) {
      if (row.sealable) return "可封样";
      if (row.status === "closed") return "闭批拦封";
      if (row.status === "released") return "已发运拦封";
      return "";
    }
  },
  template: `
  <div class="view-lots">
    <div class="view-head">
      <h2 class="section-title">矿批台账</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>mine_name</th><th>ore_kind</th><th>gross_tonnes</th><th>status</th><th>sealed_count</th><th>封样位</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td><td>{{ row.mine_name }}</td><td>{{ row.ore_kind }}</td><td>{{ row.gross_tonnes }}</td><td>{{ row.status }}</td><td>{{ row.sealed_count }}</td>
            <td><span class="badge" :class="{'stub': !row.sealable}" v-if="lotBadge(row)">{{ lotBadge(row) }}</span></td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 接口 /api/lots</p>
    </div>
    <section class="panel help">
      <h3>业务提示</h3>
      <p>矿批取样后须先封样冻结，才能出具正式品位证并回写交割吨位。</p>
      <p>闭批（closed）矿批封样位为「闭批拦封」，账实不得漂移。</p>
      <p>扣湿锁定后方可交割；交割回写后方可发运放行。</p>
    </section>
  </div>`
};
