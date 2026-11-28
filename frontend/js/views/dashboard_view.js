window.SB_VIEWS = window.SB_VIEWS || {};
window.SB_VIEWS["dashboard-view"] = {
  template: `
  <div>
    <div class="panel">
      <h2>总览</h2>
      <p class="lead">{{ meta.skeleton || "加载中…" }}</p>
      <div class="stats">
        <div class="stat" v-for="s in cards" :key="s.k"><b>{{ s.v }}</b><span>{{ s.l }}</span></div>
      </div>
      <p v-if="meta.draft_playlist_items" class="warn-line">
        <span class="badge bad">埋雷</span>
        正式条目中发现 {{ meta.draft_playlist_items }} 条草稿/退役素材引用，清单不可上屏，请先升正或移除。
      </p>
    </div>
  </div>`,
  data() { return { meta: {}, cards: [] }; },
  async mounted() {
    const d = await SB.api("/api/dashboard");
    this.meta = d;
    this.cards = [
      { k: "screens", l: "屏幕总数", v: d.screens },
      { k: "online", l: "在线屏幕", v: d.online_screens },
      { k: "assets", l: "可播素材", v: d.ready_assets },
      { k: "pubs", l: "正式发布", v: d.official_publications },
      { k: "shadows", l: "待升正影子", v: d.open_shadows },
      { k: "ov", l: "生效覆盖", v: d.active_overrides },
      { k: "draft", l: "草稿污染条目", v: d.draft_playlist_items },
    ];
  }
};
