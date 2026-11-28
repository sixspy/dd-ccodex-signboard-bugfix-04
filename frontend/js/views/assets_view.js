window.SB_VIEWS = window.SB_VIEWS || {};
window.SB_VIEWS["assets-view"] = {
  template: `
  <div>
    <div class="panel">
      <h2>素材台账</h2>
      <p class="lead">图片 / 视频 / 网页页 / 滚动条，可播后才能进清单；草稿只可进影子草案。</p>
      <div class="row-form">
        <input v-model="form.code" placeholder="编码" />
        <input v-model="form.title" placeholder="标题" />
        <select v-model="form.kind"><option>image</option><option>video</option><option>html</option><option>ticker</option></select>
        <input v-model="form.resolution" placeholder="分辨率" />
        <select v-model="form.status"><option>draft</option><option>ready</option></select>
        <button class="primary" @click="create">登记素材</button>
      </div>
      <p class="err" v-if="error">{{ error }}</p>
      <p class="ok" v-if="msg">{{ msg }}</p>
    </div>
    <div class="panel">
      <table>
        <thead><tr><th>编码</th><th>标题</th><th>种类</th><th>时长</th><th>分辨率</th><th>状态</th><th>可入正式清单</th><th>正式/影子引用</th><th>流转</th></tr></thead>
        <tbody>
          <tr v-for="a in items" :key="a.id">
            <td>{{ a.code }}</td><td>{{ a.title }}</td><td>{{ a.kind_label }}</td>
            <td>{{ a.duration_sec }}s</td><td>{{ a.resolution }}</td>
            <td><span class="badge" :class="a.status === 'ready' ? '' : 'bad'">{{ a.status_label }}</span></td>
            <td><span class="badge" :class="a.can_enter_playlist ? '' : 'bad'">{{ a.can_enter_playlist ? "可入" : "不可入" }}</span></td>
            <td>{{ a.official_item_count }} / {{ a.shadow_item_count }}</td>
            <td>
              <button class="ghost" v-if="a.status !== 'ready'" @click="setStatus(a, 'ready')">置可播</button>
              <button class="ghost" v-else @click="setStatus(a, 'draft')">回草稿</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>`,
  data() { return { items: [], error: "", msg: "", form: { code: "", title: "", kind: "image", resolution: "1920x1080", status: "draft", duration_sec: 12 } }; },
  async mounted() { await this.reload(); },
  methods: {
    async reload() { this.items = (await SB.api("/api/assets")).items; },
    async create() {
      this.error = ""; this.msg = "";
      try { await SB.api("/api/assets", { method: "POST", body: JSON.stringify(this.form) }); this.msg = "素材已登记"; await this.reload(); }
      catch (e) { this.error = e.message; }
    },
    async setStatus(a, status) {
      this.error = ""; this.msg = "";
      try {
        await SB.api("/api/assets/" + a.id, { method: "PATCH", body: JSON.stringify({ status }) });
        this.msg = "素材 " + a.code + " → " + status;
        await this.reload();
      } catch (e) { this.error = e.message; }
    }
  }
};
