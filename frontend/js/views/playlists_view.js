window.SB_VIEWS = window.SB_VIEWS || {};
window.SB_VIEWS["playlists-view"] = {
  template: `
  <div>
    <div class="panel">
      <h2>播放清单</h2>
      <p class="lead">有序素材序列；置为可播后才能发布上屏。含草稿/退役条目的清单不可上屏。</p>
      <div class="row-form">
        <select v-model.number="form.playlist_id">
          <option v-for="p in items" :key="p.id" :value="p.id">{{ p.code }} · {{ p.title }}</option>
        </select>
        <select v-model.number="form.asset_id">
          <option v-for="a in assets" :key="a.id" :value="a.id">{{ a.code }} · {{ a.status_label }}</option>
        </select>
        <input v-model.number="form.seq" type="number" placeholder="序号" />
        <input v-model.number="form.dwell_sec" type="number" placeholder="停留秒" />
        <button class="primary" @click="addOfficial">加入正式条目（甲）</button>
        <button class="ghost" @click="addShadow">加入影子草案（乙）</button>
      </div>
      <p class="hint">甲：素材须可播，整笔拒写；乙：草稿只进影子，升正前正式区零改。</p>
      <p class="err" v-if="error">{{ error }}</p>
      <p class="ok" v-if="msg">{{ msg }}</p>
    </div>

    <div class="panel">
      <table>
        <thead><tr><th>编码</th><th>标题</th><th>状态</th><th>过渡</th><th>正式条目</th><th>影子草案</th><th>可上屏</th><th>判读</th></tr></thead>
        <tbody>
          <tr v-for="p in items" :key="p.id" @click="select(p)" style="cursor:pointer">
            <td>{{ p.code }}</td><td>{{ p.title }}</td>
            <td><span class="badge" :class="p.status === 'ready' ? '' : 'warn'">{{ p.status }}</span></td>
            <td>{{ p.transition }}</td>
            <td>{{ p.item_count }}<span v-if="p.draft_item_count" class="badge bad">{{ p.draft_item_count }} 草稿</span></td>
            <td>{{ p.shadow_count }}</td>
            <td><span class="badge" :class="p.ready_to_publish ? '' : 'bad'">{{ p.ready_to_publish ? "可上屏" : "不可上屏" }}</span></td>
            <td class="muted">{{ p.blocked_reason || "—" }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="panel" v-if="detail.playlist">
      <h3>{{ detail.playlist.code }} · 条目明细</h3>
      <table>
        <thead><tr><th>序</th><th>素材</th><th>素材状态</th><th>停留</th></tr></thead>
        <tbody>
          <tr v-for="i in detail.items" :key="i.id">
            <td>{{ i.seq }}</td><td>{{ i.asset_code }} · {{ i.asset_title }}</td>
            <td><span class="badge" :class="i.asset_status === 'ready' ? '' : 'bad'">{{ i.asset_status }}</span></td>
            <td>{{ i.dwell_sec }}s</td>
          </tr>
        </tbody>
      </table>
      <h3>影子草案</h3>
      <table v-if="detail.shadow_items.length">
        <thead><tr><th>序</th><th>素材</th><th>素材状态</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="s in detail.shadow_items" :key="s.id">
            <td>{{ s.seq }}</td><td>{{ s.asset_code }} · {{ s.asset_title }}</td>
            <td><span class="badge" :class="s.asset_status === 'ready' ? '' : 'warn'">{{ s.asset_status }}</span></td>
            <td><button class="ghost" @click="promote(s)">升正</button></td>
          </tr>
        </tbody>
      </table>
      <p class="hint" v-else>无影子草案。</p>
    </div>
  </div>`,
  data() {
    return {
      items: [], assets: [], detail: { playlist: null, items: [], shadow_items: [] },
      error: "", msg: "",
      form: { playlist_id: null, asset_id: null, seq: 1, dwell_sec: 10 }
    };
  },
  async mounted() {
    await this.reload();
    await this.reloadAssets();
    if (this.items.length) this.form.playlist_id = this.items[0].id;
    if (this.assets.length) this.form.asset_id = this.assets[0].id;
  },
  methods: {
    async reload() { this.items = (await SB.api("/api/playlists")).items; },
    async reloadAssets() { this.assets = (await SB.api("/api/assets")).items; },
    async select(p) { this.detail = await SB.api("/api/playlists/" + p.id); this.form.playlist_id = p.id; },
    async addOfficial() {
      this.error = ""; this.msg = "";
      try {
        await SB.api("/api/playlists/" + this.form.playlist_id + "/items", { method: "POST", body: JSON.stringify(this.form) });
        this.msg = "正式条目已加入"; await this.reload(); await this.select({ id: this.form.playlist_id });
      } catch (e) { this.error = e.message; }
    },
    async addShadow() {
      this.error = ""; this.msg = "";
      try {
        const r = await SB.api("/api/playlists/" + this.form.playlist_id + "/shadow-items", { method: "POST", body: JSON.stringify(this.form) });
        this.msg = "影子草案已写入 id=" + r.id; await this.reload(); await this.select({ id: this.form.playlist_id });
      } catch (e) { this.error = e.message; }
    },
    async promote(s) {
      this.error = ""; this.msg = "";
      try {
        await SB.api("/api/playlists/" + this.form.playlist_id + "/shadow-items/" + s.id + "/promote", { method: "POST", body: "{}" });
        this.msg = "影子已升正"; await this.reload(); await this.select({ id: this.form.playlist_id });
      } catch (e) { this.error = e.message; }
    }
  }
};
