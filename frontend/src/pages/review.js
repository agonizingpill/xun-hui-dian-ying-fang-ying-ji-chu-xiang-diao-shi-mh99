import {el} from '../dom.js';
import {studio} from '../booth-api.js';
import {adjudications as adjStates, artifacts, fields, scoreboards as boardStates} from '../booth-state.js';
import {input, percent, select, submit} from '../inputs.js';
import {status, titleBlock} from '../widgets.js';
import {tag} from '../components/status-tag.js';

const CATEGORY_OPTIONS = Object.entries(artifacts).map(([value, text]) => [value, text]);
const REVIEWER_ROLES = ['reviewer', 'reviewer2'];

function verdictLines(item, role) {
  return el('ul', {class: 'verdict-list'}, item.verdicts.map(v =>
    el('li', {}, el('span', {class: 'mono'}, v.reviewer),
      v.category === null || v.category === undefined
        ? el('em', {}, '双盲封存，定案前不可见')
        : tag(artifacts, v.category))));
}

function measurementLines(item) {
  const m = item.measurement;
  const sealed = !('artifact' in m);
  return el('div', {class: 'measure-blind'},
    el('p', {class: 'mono'}, m.code + ' · ' + m.card + ' · 电气 ' + m.receipt_revision + ' · 光学 ' + m.optical_epoch),
    el('p', {}, Object.entries(fields).map(([key, label]) => label + ' ' + Number(m[key]).toFixed(2)).join(' · ')),
    sealed
      ? el('p', {class: 'callout'}, '模型判别已封存：定案前复核账号看不到模型答案')
      : el('p', {}, '模型判别 ', tag(artifacts, m.artifact), el('span', {class: 'mono'}, ' · ' + percent(m.probability))));
}

function worklistCard(item, role, onPick) {
  const a = item.adjudication;
  const pickable = a.state !== 'revoked' &&
    ((REVIEWER_ROLES.includes(role) && ['open', 'disputed'].includes(a.state)) ||
     role === 'chief');
  return el('article', {class: 'record adjudication'},
    el('h3', {class: 'mono'}, a.code, ' ', tag(adjStates, a.state)),
    measurementLines(item),
    verdictLines(item, role),
    a.state === 'revoked'
      ? el('p', {class: 'mono'}, '撤销原因：' + (a.revoke_reason || '—'))
      : null,
    a.final_category ? el('p', {}, '定案类别 ', tag(artifacts, a.final_category),
      el('span', {class: 'mono'}, ' · ' + (a.finalized_by || ''))) : null,
    pickable ? el('button', {type: 'button', class: 'quiet', onclick: () => onPick(a.code)}, '填入操作面板') : null);
}

function scoreTable(board, live) {
  const data = board ? board.categories : (live ? live.categories : null);
  if (!data) return status('暂无已定案样本。');
  const rows = Object.entries(data);
  return el('div', {class: 'scroll'}, el('table', {},
    el('thead', {}, el('tr', {},
      ['定案类别', '定案数', '模型判干净', '漏判数', '漏判比例'].map(x => el('th', {scope: 'col'}, x)))),
    el('tbody', {}, rows.map(([label, stats]) =>
      el('tr', {}, el('td', {}, artifacts[label]),
        el('td', {}, String(stats.finalized)),
        el('td', {}, String(stats.model_clean)),
        el('td', {}, String(stats.missed)),
        el('td', {}, percent(stats.miss_rate)))))));
}

export async function review(root, role) {
  const ledger = el('section', {class: 'ledger'});
  const action = el('section', {class: 'action'});
  const chosen = {code: ''};

  async function load(message) {
    const [work, board] = await Promise.all([studio.reviewWorklist(), studio.scoreboard()]);
    const items = work.items;
    ledger.replaceChildren(
      el('h2', {}, '收场双盲定案'),
      message ? status(message, 'ok') : null,
      items.length ? el('div', {class: 'records'}, items.map(item =>
        worklistCard(item, role, code => {
          chosen.code = code;
          const field = action.querySelector('[name=adjudication_code]');
          if (field) field.value = code;
          action.scrollIntoView({behavior: 'smooth', block: 'nearest'});
        }))) : status('还没有复核任务，可在校准卡判别页发起定案。'),
      el('h2', {}, '漏判成绩（按定案类别）'),
      board.active
        ? el('div', {class: 'callout'}, '发布中快照 ', el('strong', {class: 'mono'}, board.active.code),
            ' · v' + board.active.version, tag(boardStates, board.active.state),
            el('p', {class: 'mono'}, '发布于 ' + new Date(board.active.published_at).toLocaleString('zh-CN')))
        : status('当前没有发布中的成绩；撤销定案会自动撤下成绩。'),
      scoreTable(board.active, board.live_preview),
      board.live_preview ? el('p', {class: 'mono'},
        '实时待发布：定案 ' + board.live_preview.summary.finalized_total +
        ' · 异常 ' + board.live_preview.summary.anomaly_total +
        ' · 总漏判率 ' + percent(board.live_preview.summary.overall_miss_rate)) : null,
      el('h3', {}, '历史快照'),
      board.history.length ? el('div', {class: 'film'}, board.history.map(h =>
        el('details', {}, el('summary', {class: 'mono'}, h.code + ' · v' + h.version + ' ', tag(boardStates, h.state)),
          el('p', {class: 'mono'}, '发布 ' + h.published_by + ' · ' + new Date(h.published_at).toLocaleString('zh-CN')),
          h.withdrawn_at ? el('p', {class: 'mono'}, '撤下 ' + h.withdrawn_by + ' · ' +
            new Date(h.withdrawn_at).toLocaleString('zh-CN')) : null,
          scoreTable(h, null)))) : status('暂无历史快照。'));

    action.replaceChildren(el('h2', {}, '复核操作'));
    if (role === 'viewer') {
      action.append(status('只读访客仅查看，不参与定案与发布。'));
      return;
    }
    if (REVIEWER_ROLES.includes(role)) {
      action.append(
        el('p', {class: 'callout'}, '双盲规则：你看不到模型判别和另一名复核员的答案；意见提交后不可更改。'),
        submit('verdict', [
          input('adjudication_code', '定案单号', {placeholder: 'ADJ-M6-A01', value: chosen.code}),
          select('category', '你的定类', CATEGORY_OPTIONS, 'clean')],
        '提交双盲意见', async form => {
          await studio.verdict({adjudication_code: form.get('adjudication_code'),
            category: form.get('category')});
          await load('意见已封存，等待另一名复核员。');
        }));
    }
    if (role === 'chief') {
      action.append(
        submit('arbitrate', [
          input('adjudication_code', '意见不合的定案单', {placeholder: 'ADJ-M3-A01', value: chosen.code}),
          select('category', '第三人定案类别', CATEGORY_OPTIONS, 'clean')],
        '第三人定案', async form => {
          const out = await studio.arbitrate({adjudication_code: form.get('adjudication_code'),
            category: form.get('category')});
          await load('已定案：' + out.final_category);
        }),
        submit('revoke', [
          input('adjudication_code', '要撤销的已定案单', {placeholder: 'ADJ-M1-A01', value: chosen.code}),
          input('reason', '撤销原因', {placeholder: '校准卡批次错误，重新定案'})],
        '撤销定案（自动撤下成绩）', async form => {
          const out = await studio.revoke({adjudication_code: form.get('adjudication_code'),
            reason: form.get('reason')});
          chosen.code = out.reopened;
          await load('已撤销并重新开放 ' + out.reopened + '，相关成绩失效。');
        }),
        submit('publish', [input('code', '成绩快照编号', {placeholder: 'SCORE-V2'})],
        '发布漏判成绩', async form => {
          await studio.publishScoreboard({code: form.get('code')});
          await load('成绩已发布到复核页面。');
        }),
        submit('withdraw', [input('code', '要撤下的快照编号', {placeholder: 'SCORE-V1'})],
        '仅撤下成绩快照', async form => {
          await studio.withdrawScoreboard({code: form.get('code')});
          await load('快照已撤下，内容保留在历史记录。');
        }));
    }
  }

  root.replaceChildren(titleBlock('收场复核 / 双盲', '双盲定案与漏判成绩',
    '两名复核员独立定类，定案前互不可见、也看不到模型判别；意见不合由第三人定案。成绩按定案类别统计异常被判成干净的比例。'),
    el('div', {class: 'spread'}, ledger, action));
  await load();
}
