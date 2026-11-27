import {el} from '../dom.js';
import {artifacts,fields} from '../booth-state.js';
import {input,percent,submit} from '../inputs.js';
import {tag} from './status-tag.js';

export function pattern(card) {
  return el('div',{class:'cal-card',role:'img','aria-label':'校准卡 ' + card},
    ['01','02','03','04'].map(mark=>el('i',{},mark)));
}

export function votes(output) {
  return el('ul',{class:'votes'},Object.entries(output.votes).map(([label,value]) =>
    el('li',{},el('span',{},artifacts[label]),el('meter',{min:0,max:1,value,'aria-label':artifacts[label]}),
      el('span',{class:'mono'},percent(value)))));
}

export function measurement(report, extras=[]) {
  return el('details',{},el('summary',{},report.code+' · ',tag(artifacts,report.artifact),' · '+percent(report.probability)),
    el('p',{class:'mono'},report.card+' · 电气 '+report.receipt_revision+' · 光学 '+report.optical_epoch),
    el('p',{},report.source_measurement ? '原检测 '+report.source_measurement:'首次检测'),
    el('p',{},Object.entries(fields).map(([key,label])=>label+' '+report[key].toFixed(2)).join(' · ')),
    votes(report), ...extras);
}

// 双盲定案入口：复核账号对检测单发起收场定案
export function openAdjudicationForm(code, onDone) {
  return submit('adj-open-' + code,[input('code','定案单号',{placeholder:'ADJ-' + code + '-A01'})],
    '发起双盲定案',async form => {
      const {studio} = await import('../booth-api.js');
      await studio.openAdjudication({code:form.get('code'),measurement_code:code});
      await onDone(form.get('code'));
    });
}
