/* global Vue */
(function () {
  const { defineComponent } = Vue;

  const QY_SAMPLE_ID = "QY-END-MISS-01";

  const LoginView = defineComponent({
    name: "LoginView",
    props: ["api"],
    emits: ["login", "toast"],
    data() {
      return {
        username: "quay01",
        password: "quay01",
        loading: false,
        health: null,
      };
    },
    mounted() {
      this.api.health().then((h) => (this.health = h)).catch(() => {});
    },
    methods: {
      async submit() {
        this.loading = true;
        try {
          const user = await this.api.login(this.username, this.password);
          this.$emit("login", user);
        } catch (e) {
          this.$emit("toast", e.message || "登录失败");
        } finally {
          this.loading = false;
        }
      },
    },
    template: `
    <section class="panel login-panel">
      <h1>码头值班登录</h1>
      <p class="muted">账号 quay01 / quay01 · COBS/SLIP 填充帧遥测 · cobsquay-01</p>
      <form class="form-grid" @submit.prevent="submit">
        <label>值班账号<input v-model="username" autocomplete="username" /></label>
        <label>口令<input v-model="password" type="password" autocomplete="current-password" /></label>
        <button class="primary" :disabled="loading">{{ loading ? '校验中…' : '进入控制台' }}</button>
      </form>
      <p class="footnote" v-if="health">服务状态 {{ health.status }} · 库 {{ health.db }}</p>
      <p class="footnote">主链路口径：END 缺失禁出正式吊次 · 样本 QY-END-MISS-01（甲一泊位 · HOIST-ALPHA）</p>
    </section>`,
  });

  const QyConsistency = defineComponent({
    name: "QyConsistency",
    props: ["state"],
    template: `
    <div v-if="state" class="qy-consistency">
      <div class="consistency-head">
        <span :class="['badge', state.consistent ? 'badge-ok' : 'badge-bad']">
          {{ state.consistent ? '三处读口同源一致' : '存在假绿/不一致' }}
        </span>
        <span class="muted small">样本 {{ state.sample_id || '—' }} · 口径 {{ state.policy && state.policy.policy }}</span>
      </div>
      <ul class="check-list">
        <li :class="state.checks.seal_port_not_fake_green ? 'check-ok' : 'check-bad'">
          沙箱封口面：{{ state.seal_port.sealed ? '封口绿（END 收束）' : '封口红（' + state.seal_port.reason_code + '），未涂假绿' }}
        </li>
        <li :class="state.checks.formal_port_zero_for_sample ? 'check-ok' : 'check-bad'">
          正式册面：本样本匹配 {{ state.formal_port.matching_count }} 行（要求 0）
        </li>
        <li :class="state.checks.refuse_port_readable ? 'check-ok' : 'check-bad'">
          拒帧廊面：拒收/草稿 {{ state.refuse_port.count }} 条（要求可读 ≥1）
        </li>
        <li :class="state.checks.reason_aligned_across_ports ? 'check-ok' : 'check-bad'">
          原因码同源对齐：{{ state.seal_port.reason_code }}
        </li>
      </ul>
    </div>`,
  });

  const FeedView = defineComponent({
    name: "FeedView",
    components: { QyConsistency },
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        berths: [],
        feeds: [],
        form: { berth_id: 1, hoist_label: "HOIST-01", payload: "QCARGO-吊具姿态|北岸|序列001" },
        lastResult: null,
        // cobsquay-01
        qyPolicy: null,
        qySamples: [],
        rawFrameHex: "",
        rawBerthId: 1,
        rawHoist: "HOIST-ALPHA",
        qyResult: null,
        qyState: null,
        qyBusy: false,
      };
    },
    async mounted() {
      await this.refresh();
      await this.loadQyMeta();
    },
    computed: {
      helpHtml() {
        return window.CobsquayHelp ? window.CobsquayHelp.renderHelp("feed") : "";
      },
      sealClass() {
        return this.qyResult && this.qyResult.sealed ? "lamp-green" : "lamp-red";
      },
    },
    methods: {
      async refresh() {
        try {
          const b = await this.api.berths();
          this.berths = b.items || [];
          if (this.berths.length && !this.form.berth_id) {
            this.form.berth_id = this.berths[0].id;
          }
          const f = await this.api.feeds();
          this.feeds = f.items || [];
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async submitFeed() {
        try {
          const res = await this.api.feed({
            berth_id: Number(this.form.berth_id),
            hoist_label: this.form.hoist_label,
            payload: this.form.payload,
          });
          this.lastResult = res;
          this.$emit("toast", res.ok ? "投喂成功，已生成 SLIP 帧" : "投喂失败");
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async loadQyMeta() {
        try {
          this.qyPolicy = await this.api.qyPolicy();
          const s = await this.api.qySamples();
          this.qySamples = s.items || [];
          const miss = this.qySamples.find((x) => x.sample_id === QY_SAMPLE_ID);
          if (miss && !this.rawFrameHex) {
            this.rawFrameHex = miss.frame_hex;
            this.rawBerthId = miss.berth_id;
            this.rawHoist = miss.hoist_label;
          }
          await this.refreshQyState();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async choosePolicy(p) {
        if (this.qyPolicy && this.qyPolicy.policy === p) return;
        try {
          this.qyPolicy = await this.api.qySetPolicy(p);
          this.$emit("toast", "当班口径已选定：" + this.qyPolicy.name + "（全链路一致执行，不再改口）");
          await this.refreshQyState();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      loadSample(s) {
        this.rawFrameHex = s.frame_hex;
        this.rawBerthId = s.berth_id;
        this.rawHoist = s.hoist_label;
      },
      async reproduce(sampleId) {
        this.qyBusy = true;
        try {
          const res = await this.api.qyIngestSample(sampleId);
          this.qyResult = res;
          this.qyState = res.ports || null;
          this.$emit(
            "toast",
            res.accepted
              ? sampleId + " 帧检通过，已入投喂记录（升册仍需正式册确认）"
              : sampleId + " 已拒收：" + res.reason_code + " → 拒写条 #" + res.refuse_id
          );
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.payload && e.payload.message ? e.payload.message : e.message);
        } finally {
          this.qyBusy = false;
        }
      },
      async submitRawFrame() {
        if (!this.rawFrameHex.trim()) {
          this.$emit("toast", "请先填入桥吊原始帧十六进制");
          return;
        }
        this.qyBusy = true;
        try {
          const res = await this.api.qyIngest({
            frame_hex: this.rawFrameHex,
            berth_id: Number(this.rawBerthId),
            hoist_label: this.rawHoist,
            source: "feed_ui_raw",
          });
          this.qyResult = res;
          this.qyState = res.ports || null;
          this.$emit(
            "toast",
            res.accepted ? "原始帧裁决通过（封口绿）" : "原始帧被闸门拒收：" + res.reason_code
          );
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.message);
        } finally {
          this.qyBusy = false;
        }
      },
      async refreshQyState() {
        try {
          this.qyState = await this.api.qyState(QY_SAMPLE_ID);
        } catch (e) {
          /* 未登录或服务未起时静默 */
        }
      },
    },
    template: `
    <div class="qy-stack">
      <section class="panel qy-panel">
        <div class="qy-head">
          <div>
            <h2>cobsquay-01 · END 缺失禁出正式吊次</h2>
            <p class="muted">甲一泊位（B-A1）桥吊 · 吊具 HOIST-ALPHA · 样本 <code>QY-END-MISS-01</code>：帧内 END 收束缺失。
            当班口径选定后，投喂裁决、沙箱封口、正式册闸门、拒帧廊四处同一判定。</p>
          </div>
          <div class="policy-bar" v-if="qyPolicy">
            <span class="policy-label">当班口径</span>
            <div class="seg">
              <button :class="['seg-btn', { active: qyPolicy.policy === 'A' }]" @click="choosePolicy('A')">甲路径 · 即时拒写</button>
              <button :class="['seg-btn', { active: qyPolicy.policy === 'B' }]" @click="choosePolicy('B')">乙路径 · 廊内草稿</button>
            </div>
            <span class="muted small">{{ qyPolicy.rule }}</span>
          </div>
        </div>

        <div class="qy-actions">
          <button class="primary" :disabled="qyBusy" @click="reproduce('QY-END-MISS-01')">
            {{ qyBusy ? '裁决中…' : '一键复现 QY-END-MISS-01（缺END）' }}
          </button>
          <button class="ghost" @click="reproduce('QY-END-OK-01')">复现对照 QY-END-OK-01（完整帧）</button>
          <button class="ghost" @click="refreshQyState">刷新三读口同源状态</button>
        </div>

        <div class="qy-grid">
          <div class="qy-input">
            <label>桥吊原始帧 HEX（投喂口报文）
              <textarea v-model="rawFrameHex" rows="5" class="mono"></textarea>
            </label>
            <div class="inline-form">
              <label class="inline-label">泊位
                <select v-model="rawBerthId">
                  <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }} · {{ b.name }}</option>
                </select>
              </label>
              <label class="inline-label">吊具<input v-model="rawHoist" /></label>
              <button class="primary" @click="submitRawFrame">投喂原始帧并裁决</button>
            </div>
            <div class="sample-chips">
              <button v-for="s in qySamples" :key="s.sample_id" class="chip" @click="loadSample(s)">
                载入 {{ s.sample_id }}（{{ s.kind === 'end_missing' ? '缺END' : '完整' }}）
              </button>
            </div>
          </div>

          <div class="qy-verdict" v-if="qyResult">
            <h3>本次裁决</h3>
            <div :class="['seal-lamp', sealClass]">
              <span class="lamp-dot"></span>
              <span>{{ qyResult.sealed ? '封口灯绿 · END 收束完整，可走升册核对' : '封口灯红 · ' + qyResult.reason_code + '（' + qyResult.end_state + '）' }}</span>
            </div>
            <table class="kv-table">
              <tbody>
                <tr><th>结论</th><td>{{ qyResult.verdict }} · accepted={{ qyResult.accepted }}</td></tr>
                <tr><th>原因</th><td>{{ qyResult.reason_text }}</td></tr>
                <tr><th>口径/策略态</th><td>{{ qyResult.policy }} · {{ qyResult.review_state || qyResult.policy_meta.review_state }}</td></tr>
                <tr><th>投喂记录</th><td>feed #{{ qyResult.feed_id }} · 指纹 {{ (qyResult.fingerprint || '').slice(0, 16) }}</td></tr>
                <tr><th>拒写条</th><td>{{ qyResult.refuse_id ? '拒帧廊 #' + qyResult.refuse_id : '无（帧合法）' }}</td></tr>
                <tr><th>正式册</th><td><span class="pill bad">零增（formal_created=false）</span></td></tr>
                <tr><th>闸门耗时</th><td class="mono">{{ qyResult.gate_ms }} ms（服务端裁决+落库）</td></tr>
              </tbody>
            </table>
          </div>
        </div>

        <qy-consistency :state="qyState"></qy-consistency>
        <div v-html="helpHtml"></div>
      </section>

      <section class="split">
        <div class="panel">
          <h2>明文载荷投喂（COBS→SLIP 封帧）</h2>
          <p class="muted">常规入口：明文载荷经 COBS 再 SLIP 封帧，供沙箱试解与正式升册。</p>
          <form class="form-grid" @submit.prevent="submitFeed">
            <label>泊位
              <select v-model="form.berth_id">
                <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }} · {{ b.name }}</option>
              </select>
            </label>
            <label>吊具标号<input v-model="form.hoist_label" /></label>
            <label>载荷文本<textarea v-model="form.payload" rows="4"></textarea></label>
            <button class="primary">生成填充帧并入库</button>
          </form>
          <div v-if="lastResult && lastResult.ok" class="result-card">
            <h3>最近帧摘要</h3>
            <p>feed #{{ lastResult.feed_id }} · 长 {{ lastResult.stuffed_len }} 字节</p>
            <pre class="hex">{{ lastResult.stuffed_hex }}</pre>
          </div>
        </div>
        <div class="panel table-panel">
          <h3>近期投喂</h3>
          <table>
            <thead><tr><th>ID</th><th>泊位</th><th>吊具</th><th>预览</th><th>时间</th></tr></thead>
            <tbody>
              <tr v-for="row in feeds" :key="row.id">
                <td>{{ row.id }}</td><td>{{ row.berth_code }}</td><td>{{ row.hoist_label }}</td>
                <td class="mono">{{ row.payload_preview }}</td><td>{{ row.created_at }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>`,
  });

  const SandboxView = defineComponent({
    name: "SandboxView",
    components: { QyConsistency },
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        feeds: [],
        frameHex: "",
        feedId: null,
        result: null,
        cuts: [],
        cut1: null,
        lastCut: null,
      };
    },
    async mounted() {
      try {
        const f = await this.api.feeds();
        this.feeds = f.items || [];
        if (this.feeds[0]) {
          this.feedId = this.feeds[0].id;
          this.frameHex = this.feeds[0].stuffed_hex;
        }
        const c = await this.api.cuts();
        this.cuts = c.items || [];
      } catch (e) {
        this.$emit("toast", e.message);
      }
    },
    methods: {
      pickFeed(id) {
        const row = this.feeds.find((x) => x.id === id);
        if (row) this.frameHex = row.stuffed_hex;
      },
      async runDecode() {
        try {
          this.result = await this.api.sandbox({ frame_hex: this.frameHex, feed_id: this.feedId });
          this.$emit(
            "toast",
            this.result.sealed ? "沙箱试解通过 · 封口绿" : "沙箱试解失败 · 封口红：" + this.result.reason_code
          );
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async probeCanonical() {
        try {
          const r = await this.api.cutProbe(1, { sample_id: "QY-END-MISS-01" });
          this.cut1 = r;
          this.$emit("toast", "刀1 QY-END-MISS-01 → " + r.status + " / " + r.reason_code);
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async probeCut(id) {
        try {
          const r = await this.api.cutProbe(id, { frame_hex: this.frameHex });
          this.lastCut = { id: id, r: r };
          this.$emit("toast", "刀" + id + " → " + r.status + (r.reason_code ? " / " + r.reason_code : ""));
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <div class="qy-stack">
      <section class="panel qy-panel">
        <h2>刀1 复现 · 缺 END 封口假绿防线</h2>
        <p class="muted">填充帧沙箱的封口灯必须由统一裁决驱动：QY-END-MISS-01 缺 END 时亮红，
        且同一裁决同步写入拒帧廊、挡住正式册，不允许沙箱独自亮绿。</p>
        <div class="qy-actions">
          <button class="primary" @click="probeCanonical">刀1 一键复现 QY-END-MISS-01</button>
          <span v-if="cut1" class="muted small">最近刀1：{{ cut1.status }} · {{ cut1.reason_code }} · 三读口一致={{ cut1.ports_consistent }}</span>
        </div>
        <qy-consistency v-if="cut1 && cut1.result && cut1.result.ports" :state="cut1.result.ports"></qy-consistency>
      </section>

      <section class="panel">
        <h2>填充帧沙箱</h2>
        <p class="muted">在此试解 SLIP+COBS，不写正式吊次册；十五刀探测返回 pending 空桩（刀1 真实复现除外）。</p>
        <div class="sandbox-grid">
          <label>关联投喂
            <select v-model="feedId" @change="pickFeed(Number(feedId))">
              <option v-for="f in feeds" :key="f.id" :value="f.id">#{{ f.id }} {{ f.hoist_label }}</option>
            </select>
          </label>
          <label>帧十六进制<textarea v-model="frameHex" rows="6" class="mono"></textarea></label>
          <button class="primary" @click="runDecode">试解帧</button>
        </div>
        <div v-if="result" class="result-card" :class="{ ok: result.sealed, bad: !result.sealed }">
          <h3>试解结果</h3>
          <div :class="['seal-lamp', result.sealed ? 'lamp-green' : 'lamp-red']">
            <span class="lamp-dot"></span>
            <span>封口灯：{{ result.sealed ? '绿 · END 收束完整' : '红 · 未封口（' + result.reason_code + '）' }}</span>
          </div>
          <p>通过：{{ result.decode_ok ? '是' : '否' }} · 边界态 {{ result.end_state }}</p>
          <p v-if="result.slip_error">SLIP：{{ result.slip_error }}</p>
          <p v-if="result.cobs_error">COBS：{{ result.cobs_error }}</p>
          <p v-if="result.roundtrip">往返载荷 {{ result.roundtrip.payload_hex }}</p>
        </div>
        <div v-if="lastCut" class="result-card">
          <h3>刀{{ lastCut.id }} 探测返回</h3>
          <p>status={{ lastCut.r.status }} · writes_formal={{ lastCut.r.writes_formal }}<span v-if="lastCut.r.reason_code"> · reason={{ lastCut.r.reason_code }}</span></p>
        </div>
        <div class="cuts-grid">
          <button v-for="c in cuts" :key="c.cut_id" class="ghost" @click="probeCut(c.cut_id)">
            刀{{ c.cut_id }} {{ c.title }}
          </button>
        </div>
      </section>
    </div>`,
  });

  const FormalView = defineComponent({
    name: "FormalView",
    components: { QyConsistency },
    props: ["api"],
    emits: ["toast"],
    data() {
      return { items: [], feedId: "", versionId: 1, qyState: null };
    },
    async mounted() {
      await this.load();
      try {
        this.qyState = await this.api.qyState(QY_SAMPLE_ID);
      } catch (e) { /* ignore */ }
    },
    methods: {
      async load() {
        try {
          const res = await this.api.formalList();
          this.items = res.items || [];
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async refreshQy() {
        try {
          this.qyState = await this.api.qyState(QY_SAMPLE_ID);
        } catch (e) { /* ignore */ }
      },
      async commit() {
        try {
          const res = await this.api.formalCommit({
            feed_id: Number(this.feedId),
            frame_version_id: Number(this.versionId),
          });
          if (res.ok) {
            this.$emit("toast", "已写入正式册 序" + res.sequence_no);
          } else {
            this.$emit("toast", res.message || res.error || "升册被闸门拒绝");
          }
          await this.load();
          await this.refreshQy();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <div class="qy-stack">
      <section class="panel qy-panel">
        <h2>END 闸门 · QY-END-MISS-01 册面核对</h2>
        <p class="muted">正式册只接收 END 收束且 SLIP/COBS 全通过、版本已登记的投喂。缺 END 帧无论从哪个入口来，
        都在升册前被硬阻并写入拒帧廊。</p>
        <qy-consistency :state="qyState"></qy-consistency>
        <div class="qy-actions"><button class="ghost" @click="refreshQy">刷新同源状态</button></div>
      </section>

      <section class="panel">
        <h2>正式吊次册</h2>
        <p class="muted">仅 decode 通过且版本已登记之投喂可升册；同一投喂帧重复升册幂等拒绝。</p>
        <div class="inline-form">
          <label>投喂 ID<input v-model="feedId" /></label>
          <label>帧版本<input v-model="versionId" type="number" min="1" /></label>
          <button class="primary" @click="commit">确认升册</button>
          <button class="ghost" @click="load">刷新</button>
        </div>
        <table>
          <thead><tr><th>序</th><th>泊位</th><th>吊具</th><th>版本</th><th>载荷</th><th>时间</th></tr></thead>
          <tbody>
            <tr v-for="row in items" :key="row.id">
              <td>{{ row.sequence_no }}</td>
              <td>{{ row.berth_code }}</td>
              <td>{{ row.hoist_label }}</td>
              <td>{{ row.version_label }}</td>
              <td class="mono">{{ row.payload_hex }}</td>
              <td>{{ row.committed_at }}</td>
            </tr>
            <tr v-if="!items.length"><td colspan="6" class="muted">册面暂无正式吊次</td></tr>
          </tbody>
        </table>
      </section>
    </div>`,
  });

  const RefuseView = defineComponent({
    name: "RefuseView",
    components: { QyConsistency },
    props: ["api"],
    emits: ["toast"],
    data() {
      return { items: [], summary: {}, probeHex: "c0c0", qyState: null, busyId: null };
    },
    async mounted() {
      await this.reload();
      await this.loadState();
    },
    methods: {
      async reload() {
        try {
          const res = await this.api.refuseList();
          this.items = res.items || [];
          this.summary = res.summary || {};
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async loadState() {
        try {
          this.qyState = await this.api.qyState(QY_SAMPLE_ID);
        } catch (e) { /* ignore */ }
      },
      async probe() {
        try {
          const r = await this.api.refuseProbe({ frame_hex: this.probeHex, source: "ui" });
          this.$emit(
            "toast",
            r.accepted ? "帧检通过，已留投喂记录" : "已登记拒收：" + r.reason_code + "（#" + r.refuse_id + "）"
          );
          await this.reload();
          await this.loadState();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async review(row, decision) {
        this.busyId = row.id + ":" + decision;
        try {
          const r = await this.api.refuseReview(row.id, decision, "值班页面核对");
          if (r && r.ok === false) {
            this.$emit("toast", (r.message || r.error) + "（缺END帧不得升册）");
          } else {
            this.$emit("toast", decision === "reject" ? "核对完成：维持拒收" : "核对动作已处理");
          }
          await this.reload();
          await this.loadState();
        } catch (e) {
          const msg = (e.payload && (e.payload.message || e.payload.error)) || e.message;
          this.$emit("toast", msg);
          await this.reload();
          await this.loadState();
        } finally {
          this.busyId = null;
        }
      },
      pillClass(row) {
        if (row.review_state === "pending_review") return "warn";
        if (row.review_state === "reviewed_rejected") return "ok";
        if (row.review_state === "promote_blocked") return "bad";
        return "bad";
      },
    },
    template: `
    <div class="qy-stack">
      <section class="panel qy-panel">
        <h2>拒帧廊 · 三读口同源</h2>
        <p class="muted">展示被拒帧与原因，禁止与正式册混读假绿。缺 END 样本在此必须有可读拒写条/草稿，
        与沙箱红灯、册面零增同源一致。</p>
        <qy-consistency :state="qyState"></qy-consistency>
      </section>

      <section class="panel">
        <h2>拒帧廊</h2>
        <p class="muted">累计 {{ summary.total || 0 }} 条 · 按原因：
          <span v-for="c in (summary.by_code || [])" :key="c.reason_code" class="code-count">{{ c.reason_code }}×{{ c.c }}</span>
        </p>
        <div class="inline-form">
          <input v-model="probeHex" class="mono wide" />
          <button @click="probe">探测并登记</button>
          <button class="ghost" @click="reload">刷新</button>
        </div>
        <table>
          <thead><tr><th>ID</th><th>来源</th><th>样本</th><th>原因</th><th>核对态</th><th>说明</th><th>帧</th><th>值班核对</th></tr></thead>
          <tbody>
            <tr v-for="row in items" :key="row.id">
              <td>{{ row.id }}</td>
              <td>{{ row.source }}</td>
              <td class="mono small">{{ row.sample_id || '—' }}</td>
              <td><span class="pill bad">{{ row.display_status }}</span></td>
              <td><span :class="['pill', pillClass(row)]">{{ row.review_label || '拒收' }}</span></td>
              <td>{{ row.reason_text }}</td>
              <td class="mono small">{{ row.frame_hex }}</td>
              <td class="review-actions">
                <template v-if="row.review_state === 'pending_review'">
                  <button class="mini" :disabled="busyId === row.id + ':reject'" @click="review(row, 'reject')">核对拒收</button>
                  <button class="mini ghost" :disabled="busyId === row.id + ':promote'" @click="review(row, 'promote')">尝试升册</button>
                </template>
                <span v-else class="muted small">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>`,
  });

  const LinePerfView = defineComponent({
    name: "LinePerfView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        board: { samples: [], aggregate: {} },
        form: { berth_id: 1, bps: 110000, budget_bps: 128000 },
        berths: [],
      };
    },
    async mounted() {
      try {
        const b = await this.api.berths();
        this.berths = b.items || [];
      } catch (e) {
        /* ignore */
      }
      await this.refresh();
    },
    methods: {
      async refresh() {
        try {
          this.board = await this.api.lineBoard();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async sample() {
        try {
          await this.api.lineSample({
            berth_id: Number(this.form.berth_id),
            bps: Number(this.form.bps),
            budget_bps: Number(this.form.budget_bps),
          });
          this.$emit("toast", "已记录线速采样");
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <section class="panel">
      <h2>线速稳定板</h2>
      <p class="muted">对比预算线速与实测，越阈不得标齐套绿。</p>
      <div class="stats">
        <div class="stat">均值 {{ Number(board.aggregate.avg_bps || 0).toFixed(0) }} bps</div>
        <div class="stat">峰值 {{ Number(board.aggregate.peak_bps || 0).toFixed(0) }} bps</div>
        <div class="stat">越阈次数 {{ board.aggregate.over_count || 0 }}</div>
      </div>
      <div class="inline-form">
        <select v-model="form.berth_id">
          <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }}</option>
        </select>
        <input v-model="form.bps" type="number" placeholder="实测 bps" />
        <input v-model="form.budget_bps" type="number" placeholder="预算 bps" />
        <button class="primary" @click="sample">录入采样</button>
      </div>
      <table>
        <thead><tr><th>泊位</th><th>实测</th><th>预算</th><th>稳定</th><th>齐套</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="s in board.samples" :key="s.id">
            <td>{{ s.berth_code }}</td>
            <td>{{ s.bps }}</td>
            <td>{{ s.budget_bps }}</td>
            <td>{{ s.stable_label }}</td>
            <td><span :class="['pill', s.kit_green && s.stable ? 'ok' : 'warn']">{{ s.kit_label }}</span></td>
            <td>{{ s.sampled_at }}</td>
          </tr>
        </tbody>
      </table>
    </section>`,
  });

  window.CobsquayViews = {
    LoginView,
    FeedView,
    SandboxView,
    FormalView,
    RefuseView,
    LinePerfView,
    QyConsistency,
  };
})();
