<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useDisplay } from 'vuetify'

/**
 * HermesLink v0.2 项目看板.
 *
 * Everything on this page is a reading from the repo/server, delivered by /api/status: no status here is
 * typed in by hand, because a board that can be edited is a board that lies. When a probe cannot run, the
 * API returns an `error` string and this page prints it instead of a zero.
 */
// BASE_URL is '/status/' in the deployed build and '/' under `npm run dev`, so one expression works in both.
const API = `${import.meta.env.BASE_URL}api/status`
const { mdAndDown } = useDisplay()
const data = ref<any>(null)
const error = ref<string | null>(null)
const loading = ref(false)
const auto = ref(true)
const fetchedAt = ref('')
let timer: number | undefined

async function load() {
  loading.value = true
  try {
    const resp = await fetch(API, { cache: 'no-store' })
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    data.value = await resp.json()
    error.value = null
    fetchedAt.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  } catch (e: any) {
    error.value = e?.message ?? String(e)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  load()
  timer = window.setInterval(() => { if (auto.value) load() }, 30_000)
})
onBeforeUnmount(() => { if (timer) window.clearInterval(timer) })

const STATUS = {
  done:       { label: '已完成', color: 'success', icon: 'mdi-check-circle' },
  doing:      { label: '进行中', color: 'warning', icon: 'mdi-progress-clock' },
  decided:    { label: '已拍板', color: 'info',    icon: 'mdi-gavel' },
  unrecorded: { label: '无记录', color: 'grey',    icon: 'mdi-help-circle-outline' },
  todo:       { label: '未开始', color: 'grey-darken-2', icon: 'mdi-circle-outline' },
} as Record<string, { label: string; color: string; icon: string }>

const statusOf = (s: string) => STATUS[s] ?? STATUS.todo

const release = computed(() => data.value?.version?.release ?? {})
const debugCh = computed(() => data.value?.version?.debug ?? {})
const unit = computed(() => data.value?.tests?.unit ?? {})
const gates = computed<any[]>(() => data.value?.tests?.gates?.rows ?? [])
const gatesError = computed<string | null>(() => data.value?.tests?.gates?.error ?? null)
const gatesGreen = computed(() => gates.value.filter((g) => g.ok).length)
const progress = computed<any[]>(() => data.value?.progress ?? [])
const commits = computed<any[]>(() => data.value?.repo?.commits ?? [])
const phases = computed<any[]>(() => data.value?.plan?.phases ?? [])
const baseline = computed<any[]>(() => data.value?.plan?.baseline ?? [])
const items = computed<any[]>(() => data.value?.plan?.items ?? [])
const product = computed(() => data.value?.product ?? {})
const repo = computed(() => data.value?.repo ?? {})

const doneCount = computed(() => progress.value.filter((p) => p.status === 'done').length)

/**
 * 当前迭代 + 它的 E2E 证据（docs/iteration.json + 最近一次覆盖整套的门禁读数）。
 * 迭代规划只从这里取：页面上不写"计划中的状态"，写的是已跑出来的读数。
 */
const it = computed<any>(() => data.value?.iteration ?? null)
const stories = computed<any[]>(() => it.value?.plan?.stories ?? [])

/** v0.4 路线图（docs/plan-v0.4.json + docs/ux-backlog.json），顺序与完成度都是文件里的读数。 */
const road = computed<any>(() => data.value?.roadmap ?? null)
const roadIterations = computed<any[]>(() => road.value?.iterations ?? [])
const backlogStatus = computed<Record<string, number>>(() => road.value?.backlog?.status ?? {})
/** 原型挂在看板同一路径下（public/ 由 vite 拷进 dist），所以从 API 地址反推即可，不写死域名。 */
const protoUrl = computed(() => API.replace(/api\/status$/, '') + 'prototype-v0.4.html')
const doneStories = computed(() => stories.value.filter((s: any) => s.status === 'done').length)

const phaseStatus = (id: string) => progress.value.find((p) => p.id === id)?.status ?? 'todo'

const fmtAge = (m?: number | null) => {
  if (m === null || m === undefined) return ''
  if (m < 60) return `${m} 分钟前`
  const h = Math.floor(m / 60)
  return h < 24 ? `${h} 小时前` : `${Math.floor(h / 24)} 天前`
}
</script>

<template>
  <v-app>
    <v-app-bar flat color="surface" elevation="1">
      <div class="d-flex align-center ga-3 px-4 w-100">
        <v-icon color="primary">mdi-view-dashboard-outline</v-icon>
        <!--
          The bar has one row to spend. On a phone the full title plus branch, sha, dirty count and reading
          time wrapped into a block that pushed the buttons sideways (owner: "标题太长，挤成一坨，折行了"),
          so small screens get a short title and only the reading time, each on a single clipped line.
        -->
        <div class="title-block">
          <div class="text-title-medium text-truncate">
            {{ mdAndDown ? 'HermesLink v0.2' : 'HermesLink · v0.2 项目看板' }}
          </div>
          <div class="text-label-small text-medium-emphasis text-truncate">
            <template v-if="!mdAndDown">
              {{ repo.branch || '—' }} @ {{ repo.head || '—' }}
              <span v-if="repo.dirty">· {{ repo.dirty }} 个未提交改动</span> ·
            </template>
            {{ data?.generated_at || '—' }}
          </div>
        </div>
        <v-spacer />
        <v-switch v-if="!mdAndDown" v-model="auto" label="每 30 秒刷新" density="compact" hide-details color="primary" />
        <v-btn v-else :icon="auto ? 'mdi-autorenew' : 'mdi-sync-off'" variant="text"
               :color="auto ? 'primary' : undefined" @click="auto = !auto" />
        <v-btn size="small" variant="tonal" :loading="loading" prepend-icon="mdi-refresh" @click="load">
          刷新
        </v-btn>
      </div>
    </v-app-bar>

    <v-main>
      <v-container :class="mdAndDown ? 'py-3 px-2' : 'py-5'" max-width="1440">
        <div class="board">
        <v-alert v-if="error" type="error" variant="tonal">
          取数失败：{{ error }}
        </v-alert>
        <v-alert v-if="data?.product?.error" type="warning" variant="tonal">
          产品读数取不到：{{ data.product.error }}
        </v-alert>
        <v-alert v-if="data?.build?.stale" type="warning" variant="tonal">
          看板前端未重新构建：{{ data.build.detail || `${data.build.src_file} 改于 ${data.build.src_at}，
          页面产物是 ${data.build.dist_at}` }}。跑 <code>cd tools/dashboard && npm run build</code>。
        </v-alert>

        <!-- 四个数一眼看完：发的是哪一版、测试什么状态、有多少事等你、门禁绿了几条 -->
        <div class="kpi-grid">
            <v-card class="h-100">
              <v-card-text>
                <div class="text-label-small text-medium-emphasis">当前发布</div>
                <div class="text-headline-small">{{ release.version || '—' }}
                  <span class="text-body-medium text-medium-emphasis">({{ release.code ?? '—' }})</span>
                </div>
                <div class="text-body-small text-medium-emphasis">
                  调试通道 {{ debugCh.version || '—' }} · {{ data?.version?.published_at || '—' }}
                </div>
              </v-card-text>
            </v-card>
            <v-card class="h-100">
              <v-card-text>
                <div class="text-label-small text-medium-emphasis">App 单测</div>
                <div class="text-headline-small">
                  <span :class="unit.failures ? 'text-error' : 'text-success'">{{ unit.total ?? '—' }}</span>
                  <span class="text-body-medium text-medium-emphasis">
                    {{ unit.error ? '未跑' : `绿 · 失败 ${unit.failures}` }}
                  </span>
                </div>
                <div class="text-body-small text-medium-emphasis">
                  {{ unit.error || `${unit.at}（${fmtAge(unit.age_minutes)}）` }}
                </div>
              </v-card-text>
            </v-card>
            <v-card class="h-100">
              <v-card-text>
                <div class="text-label-small text-medium-emphasis">待你决定</div>
                <div class="text-headline-small">
                  <span :class="product.pending ? 'text-warning' : ''">{{ product.pending ?? '—' }}</span>
                  <span class="text-body-medium text-medium-emphasis">张卡</span>
                </div>
                <div class="text-body-small text-medium-emphasis">
                  {{ product.chats ?? '—' }} 个会话 · {{ product.online ?? '—' }} 个节点在线
                </div>
              </v-card-text>
            </v-card>
            <v-card class="h-100">
              <v-card-text>
                <div class="text-label-small text-medium-emphasis">门禁记录</div>
                <div class="text-headline-small">
                  {{ gatesGreen }}<span class="text-body-medium text-medium-emphasis"> / {{ gates.length }} 绿</span>
                </div>
                <div class="text-body-small text-medium-emphasis">
                  {{ gatesError || '按脚本取最新一条' }}
                </div>
              </v-card-text>
            </v-card>
        </div>

        <!-- v0.4 路线图：顺序、依赖、关键路径；backlog 的 done / open / 未量分开计 -->
        <v-card>
          <v-card-title class="d-flex align-center ga-3 flex-wrap">
            <span class="text-title-medium">v0.4 路线图</span>
            <v-chip size="small" variant="tonal" prepend-icon="mdi-map-outline">
              关键路径 {{ road?.critical_path_days ?? '—' }} 天
            </v-chip>
            <v-chip size="small" variant="tonal">
              backlog {{ road?.backlog?.total ?? 0 }} 条 · 完成 {{ backlogStatus.done ?? 0 }} ·
              未量 {{ backlogStatus.unmeasured ?? 0 }}
            </v-chip>
            <v-spacer />
            <span class="text-label-small text-medium-emphasis">{{ road?.decided_at || '—' }}</span>
          </v-card-title>
          <div class="table-wrap">
            <v-table density="compact">
              <thead>
                <tr>
                  <th style="width: 10%">迭代</th>
                  <th style="width: 26%">名称</th>
                  <th style="width: 8%">天数</th>
                  <th style="width: 8%">story</th>
                  <th style="width: 16%">依赖</th>
                  <th>未完成的读数项</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in roadIterations" :key="r.id">
                  <td class="text-body-medium font-weight-medium">{{ r.id }}</td>
                  <td class="text-body-medium">{{ r.name }}</td>
                  <td class="text-body-medium">{{ r.days }}</td>
                  <td class="text-body-medium">{{ r.stories }}</td>
                  <td class="text-body-small text-medium-emphasis">{{ (r.depends_on || []).join(' + ') || '—' }}</td>
                  <td class="text-body-small text-medium-emphasis">
                    <code v-if="r.open_refs.length" class="ref-chip">{{ r.open_refs.join('、') }}</code>
                    <span v-else>—</span>
                  </td>
                </tr>
              </tbody>
            </v-table>
          </div>
          <v-card-text v-if="road?.prototype" class="pt-2 text-body-small text-medium-emphasis">
            原型：<a :href="protoUrl" target="_blank" rel="noopener">打开原型</a>
            <span class="ml-2">（浅色/深色、常规/紧凑、时间戳方案 A/B 可切；源文件 <code>{{ road.prototype }}</code>）</span>
          </v-card-text>
        </v-card>

        <!-- 迭代：story 与它的读数；E2E 只认覆盖整套的那一次，定向复跑会标注"不代表整套" -->
        <v-card>
          <v-card-title class="d-flex align-center ga-3 flex-wrap">
            <span class="text-title-medium">迭代 {{ it?.plan?.id || '—' }}</span>
            <v-chip v-if="it?.plan?.title" size="small" variant="tonal">{{ it.plan.title }}</v-chip>
            <v-spacer />
            <span class="text-label-small text-medium-emphasis">
              {{ it?.plan?.started || '—' }} → {{ it?.plan?.ended || '进行中' }}
            </span>
          </v-card-title>
          <v-card-text class="pb-1">
            <div class="text-body-medium">{{ it?.plan?.goal || it?.plan?.error || '—' }}</div>
          </v-card-text>
          <v-card-text class="d-flex align-center ga-3 flex-wrap py-2">
            <v-chip size="small" color="success" variant="tonal" prepend-icon="mdi-check-circle">
              story {{ doneStories }}/{{ stories.length }}
            </v-chip>
            <template v-if="it?.sweep && !it.sweep.error">
              <v-chip size="small" :color="it.sweep.red ? 'warning' : 'success'" variant="tonal"
                      :prepend-icon="it.sweep.scope === 'suite' ? 'mdi-shield-check' : 'mdi-shield-half-full'">
                E2E {{ it.sweep.green }} 绿 / {{ it.sweep.red }} 红
              </v-chip>
              <span class="text-body-small text-medium-emphasis">
                {{ it.sweep.gates }} 条 · {{ it.sweep.at }} · {{ Math.round((it.sweep.seconds || 0) / 60) }} 分钟 ·
                {{ it.sweep.scope === 'suite' ? '整套' : '定向复跑（不代表整套）' }}
              </span>
            </template>
            <span v-else class="text-body-small text-medium-emphasis">
              E2E：{{ it?.sweep?.error || '无记录' }}
            </span>
          </v-card-text>
          <div v-if="it?.sweep?.red_names?.length" class="px-4 pb-2 text-body-small">
            红：<code class="red-name">{{ it.sweep.red_names.join('、') }}</code>
          </div>
          <div class="table-wrap">
            <v-table density="compact">
              <thead>
                <tr>
                  <th style="width: 5%">#</th>
                  <th style="width: 14%">类别</th>
                  <th>故事</th>
                  <th style="width: 9%">状态</th>
                  <th>读数</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="s in stories" :key="s.id">
                  <td class="text-body-medium font-weight-medium">{{ s.id }}</td>
                  <td class="text-body-small text-medium-emphasis">{{ s.kind }}</td>
                  <td class="text-body-medium">{{ s.title }}</td>
                  <td>
                    <v-chip :color="s.status === 'done' ? 'success' : 'warning'" size="small" variant="tonal">
                      {{ s.status === 'done' ? '完成' : s.status }}
                    </v-chip>
                  </td>
                  <td class="text-body-small text-medium-emphasis">{{ s.reading }}</td>
                </tr>
              </tbody>
            </v-table>
          </div>
          <v-card-text v-if="it?.plan?.known_volatility?.length" class="pt-3">
            <div class="text-label-small text-medium-emphasis mb-1">已知波动（归档，不单独开轮次）</div>
            <div v-for="v in it.plan.known_volatility" :key="v" class="text-body-small text-medium-emphasis">
              · {{ v }}
            </div>
          </v-card-text>
          <v-card-text v-if="it?.plan?.next_iteration?.length" class="pt-0">
            <div class="text-label-small text-medium-emphasis mb-1">下一迭代候选</div>
            <v-chip v-for="n in it.plan.next_iteration" :key="n" size="small" variant="outlined" class="mr-2 mb-1">
              {{ n }}
            </v-chip>
          </v-card-text>
        </v-card>

        <!-- 进度：每项都带证据串，读者可以照着复跑 -->
        <v-card>
          <v-card-title class="d-flex align-center ga-3">
            <span class="text-title-medium">v0.2 进度</span>
            <v-chip size="small" variant="tonal" color="success">{{ doneCount }}/{{ progress.length }} 完成</v-chip>
            <v-spacer />
            <span class="text-label-small text-medium-emphasis">证据来自计划 §7 的核对命令，逐条实跑</span>
          </v-card-title>
          <div class="table-wrap">
          <v-table density="compact">
            <thead>
              <tr>
                <th style="width: 8%">项</th>
                <th style="width: 14%">名称</th>
                <th style="width: 12%">状态</th>
                <th>证据（可复跑）</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in progress" :key="p.id">
                <td class="text-body-medium font-weight-medium">{{ p.id }}</td>
                <td class="text-body-medium">{{ p.name }}</td>
                <td>
                  <v-chip :color="statusOf(p.status).color" size="small" variant="tonal"
                          :prepend-icon="statusOf(p.status).icon">
                    {{ statusOf(p.status).label }}
                  </v-chip>
                </td>
                <td class="text-body-small text-medium-emphasis">{{ p.evidence }}</td>
              </tr>
            </tbody>
          </v-table>
          </div>
        </v-card>

        <div class="two-col">
            <v-card class="h-100">
              <v-card-title class="text-title-medium">排期窗口</v-card-title>
              <v-card-text>
                <div v-for="ph in phases" :key="ph.window + ph.id" class="phase">
                  <v-chip size="small" variant="outlined" class="phase__window">{{ ph.window }}</v-chip>
                  <span class="text-body-medium phase__id">{{ ph.id }}</span>
                  <v-chip :color="statusOf(phaseStatus(ph.id)).color" size="small" variant="tonal"
                          class="phase__status">
                    {{ statusOf(phaseStatus(ph.id)).label }}
                  </v-chip>
                  <span class="text-body-small phase__title">{{ ph.title }}</span>
                </div>
              </v-card-text>
            </v-card>
            <v-card class="h-100">
              <v-card-title class="text-title-medium">最近提交</v-card-title>
              <v-card-text style="max-height: 320px; overflow: auto">
                <div v-for="c in commits.slice(0, 12)" :key="c.sha" class="py-1">
                  <div class="text-body-small">
                    <span class="text-medium-emphasis">{{ c.at }}</span>
                    <span class="text-medium-emphasis"> · {{ c.sha }}</span>
                  </div>
                  <div class="text-body-medium">{{ c.subject }}</div>
                </div>
              </v-card-text>
            </v-card>
        </div>

        <v-card>
          <v-card-title class="d-flex align-center">
            <span class="text-title-medium">门禁读数</span>
            <v-spacer />
            <span class="text-label-small text-medium-emphasis">
              每条由 gw/tests/record_gate.py 追加，同一脚本显示最新一条
            </span>
          </v-card-title>
          <div class="table-wrap">
          <v-table density="compact">
            <thead>
              <tr>
                <th style="width: 26%">门禁</th>
                <th style="width: 10%">结果</th>
                <th style="width: 16%">通过</th>
                <th style="width: 16%">时间</th>
                <th style="width: 10%">耗时</th>
                <th>摘要</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!gates.length">
                <td colspan="6" class="text-body-small text-medium-emphasis">
                  {{ gatesError || '还没有记录：跑 gw/tests/record_gate.py <脚本>' }}
                </td>
              </tr>
              <tr v-for="g in gates" :key="g.name">
                <td class="text-body-medium font-weight-medium">{{ g.name }}</td>
                <td>
                  <v-chip :color="g.ok ? 'success' : 'error'" size="small" variant="tonal">
                    {{ g.ok ? '绿' : '红' }}
                  </v-chip>
                </td>
                <td class="text-body-small">{{ g.passed }} / {{ g.passed + g.failed }}</td>
                <td class="text-body-small">{{ g.at }}</td>
                <td class="text-body-small">{{ g.seconds }}s</td>
                <td class="text-body-small text-medium-emphasis">{{ g.summary }}</td>
              </tr>
            </tbody>
          </v-table>
          </div>
        </v-card>

        <v-expansion-panels variant="accordion">
          <v-expansion-panel title="计划基线（文档 §1，写这份计划时的实测）">
            <v-expansion-panel-text>
              <div class="table-wrap">
          <v-table density="compact">
                <thead>
                  <tr><th style="width: 22%">项</th><th style="width: 33%">读数</th><th>来源</th></tr>
                </thead>
                <tbody>
                  <tr v-for="(b, i) in baseline" :key="i">
                    <td class="text-body-small font-weight-medium">{{ b.item }}</td>
                    <td class="text-body-small">{{ b.reading }}</td>
                    <td class="text-body-small text-medium-emphasis">{{ b.source }}</td>
                  </tr>
                </tbody>
              </v-table>
              </div>
            </v-expansion-panel-text>
          </v-expansion-panel>
          <v-expansion-panel title="每项的「做完」与门禁（文档 §3）">
            <v-expansion-panel-text>
              <div class="table-wrap">
          <v-table density="compact">
                <thead>
                  <tr><th style="width: 8%">项</th><th style="width: 40%">定义完成</th><th>门禁 / 读数</th></tr>
                </thead>
                <tbody>
                  <tr v-for="it in items" :key="it.id">
                    <td class="text-body-small font-weight-medium">{{ it.id }}</td>
                    <td class="text-body-small">{{ it.done_when }}</td>
                    <td class="text-body-small text-medium-emphasis">{{ it.gate }}</td>
                  </tr>
                </tbody>
              </v-table>
              </div>
            </v-expansion-panel-text>
          </v-expansion-panel>
          <v-expansion-panel title="数据来源与复查方式">
            <v-expansion-panel-text>
              <div class="text-body-small">
                <p>页面只读，不写仓库、不发版、不动数据库。每个数字都由
                  <code>tools/dashboard/collect.py</code> 现场跑命令取得：</p>
                <ul>
                  <li>版本与通道：<code>~/.hermes/hermeslink-latest-app.json</code></li>
                  <li>单测：<code>app/app/build/test-results/testDebugUnitTest/*.xml</code>（显示跑完的时间与年龄）</li>
                  <li>门禁：<code>gw/tests/gate_results.jsonl</code>（<code>record_gate.py</code> 追加）</li>
                  <li>进度探针：计划 §7 的 grep 命令 + 门禁结果的组合</li>
                  <li>产品读数：网关 <code>/api/v1/pending</code> 与 <code>/api/v1/contacts</code></li>
                </ul>
                <p class="text-medium-emphasis">最后刷新 {{ fetchedAt }}</p>
              </div>
            </v-expansion-panel-text>
          </v-expansion-panel>
        </v-expansion-panels>

        <div class="text-label-small text-medium-emphasis">
          HermesLink 项目看板 · 只读 · {{ data?.generated_at || '—' }}
        </div>
        </div>
      </v-container>
    </v-main>
  </v-app>
</template>

<style scoped>
.ref-chip { margin-right: 8px; opacity: .85; }
.red-name { margin-right: 10px; }
.red-name::after { content: "·"; margin-left: 10px; color: rgb(var(--v-theme-on-surface-variant)); }
.red-name:last-child::after { content: ""; }
/*
 * Tables scroll inside their card instead of being clipped: on a 390 px phone the evidence column
 * is otherwise cut off mid-sentence inside a 358 px card. Only this wrapper scrolls sideways -
 * the page itself never does.
 */
/* The flex child must be allowed to shrink, or text-truncate has nothing to truncate. */
.title-block {
  flex: 1 1 auto;
  min-width: 0;
}
/*
 * A schedule row is two facts and a verdict: when, which item, and how far along. On a desktop that is
 * one line; on a phone the four fixed widths left the Chinese title about 60 px, so it read as a vertical
 * strip. Narrow screens give the title its own line instead of squeezing it.
 */
.phase {
  display: grid;
  grid-template-columns: auto auto minmax(0, 1fr) auto;
  grid-template-areas: "win id title status";
  gap: 8px 12px;
  align-items: center;
  padding: 6px 0;
}
.phase__window {
  grid-area: win;
  justify-self: start;
}
.phase__id {
  grid-area: id;
}
.phase__title {
  grid-area: title;
  min-width: 0;
}
.phase__status {
  grid-area: status;
  justify-self: end;
}
@media (max-width: 599px) {
  .phase {
    grid-template-columns: auto minmax(0, 1fr) auto;
    grid-template-areas:
      "win id status"
      "title title title";
    gap: 4px 8px;
  }
}

/*
 * Spacing is a rule, not a per-block class: one gap for the cards inside a group, one for the sections.
 * Two values total (phone 12/16, desktop 16/24), so nothing can drift to 4 or 8 px again.
 */
.board {
  display: grid;
  gap: 16px;
}
.kpi-grid {
  display: grid;
  gap: 12px;
  grid-template-columns: minmax(0, 1fr);
}
.two-col {
  display: grid;
  gap: 12px;
  grid-template-columns: minmax(0, 1fr);
}
@media (min-width: 600px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (min-width: 960px) {
  .board {
    gap: 24px;
  }
  .kpi-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 16px;
  }
  .two-col {
    grid-template-columns: 7fr 5fr;
    gap: 16px;
  }
}
.table-wrap {
  overflow-x: auto;
}
.table-wrap :deep(table) {
  min-width: 540px;
}
</style>
