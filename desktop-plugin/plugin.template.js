/**
 * FlowForge — desktop app page (GENERATED from desktop-plugin/plugin.template.js by
 * build-desktop.mjs; edit the template or dashboard/ui/*, then rebuild).
 *
 * Standalone desktop plugin: no unified-package marker, so it loads enabled like any
 * ordinary plugin and shows up in the left rail beside Security and the other tool pages.
 *
 * Registers:
 *   /flowforge  page  — the builder UI in a sandboxed frame
 *   sidebar nav row   — "FlowForge" in the rail, lit on the route
 *   ⌘K command        — "FlowForge: цепочки агентов"
 *
 * The shell document is embedded below, so the page needs no HTML fetch: the frame runs
 * with an opaque origin and only its JSON API calls travel through ctx.rest.
 *
 * Frame ↔ host protocol (every message carries the per-mount token, so a foreign frame can
 * neither call the API nor answer for us):
 *   frame → host  { type: 'ff-api', token, id, path, method, body }
 *   host → frame  { type: 'ff-api-result', token, id, ok, data | error }
 *
 * Plain ESM, loaded uncompiled: only @hermes/plugin-sdk, react and react/jsx-runtime.
 */

import { COMPOSER_AREAS, useComposerSession, PALETTE_AREA, ROUTES_AREA, SIDEBAR_NAV_AREA, SandboxedFrame, host } from '@hermes/plugin-sdk'
import { jsx } from 'react/jsx-runtime'
import { useCallback, useEffect, useState } from 'react'

const ID = 'flowforge'
const PATH = '/flowforge'

/** The whole builder UI (index.html + styles + bundled modules) as one document. */
const DOCUMENT = "__FLOWFORGE_DOCUMENT__"

const newToken = () => `${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36)}`

/** One mount's relay: the ctx to call with, and the token its frame must present. */
const relay = { ctx: null, token: null }

if (typeof window !== 'undefined') {
  window.addEventListener('message', event => {
    const data = event.data || {}
    if (data.type !== 'ff-api' || !relay.token || data.token !== relay.token) return
    const frame = event.source
    const answer = (ok, payload) => {
      try {
        frame.postMessage(
          ok
            ? { type: 'ff-api-result', token: relay.token, id: data.id, ok: true, data: payload }
            : { type: 'ff-api-result', token: relay.token, id: data.id, ok: false, error: String(payload || 'Ошибка') },
          '*'
        )
      } catch {
        /* the frame went away mid-call */
      }
    }
    if (!relay.ctx || typeof relay.ctx.rest !== 'function') {
      return answer(false, 'ctx.rest недоступен: плагин загружен без backend-доступа')
    }
    Promise.resolve()
      .then(() => relay.ctx.rest(data.path, { method: data.method || 'GET', body: data.body }))
      .then(result => answer(true, result))
      .catch(error => answer(false, (error && error.message) || error))
  })
}

function FlowForgePage() {
  const [generation, setGeneration] = useState(0)
  const [token, setToken] = useState(newToken())

  const reloadFrame = useCallback(() => {
    setToken(newToken())
    setGeneration(value => value + 1)
  }, [])

  useEffect(() => {
    relay.token = token
    return () => {
      if (relay.token === token) relay.token = null
    }
  }, [token])

  const document = DOCUMENT.replace('"__FF_TOKEN__"', () => JSON.stringify(token))
  const src = `data:text/html;charset=utf-8,${encodeURIComponent(document)}`

  return jsx('div', {
    className: 'flex h-full min-h-0 flex-col',
    children: [
      jsx('div', {
        className: 'flex items-center gap-2 border-b border-(--ui-stroke-secondary) px-3 py-1 text-xs',
        children: [
          jsx('span', { className: 'font-medium', children: 'FlowForge' }),
          jsx('span', {
            className: 'text-(--ui-text-tertiary)',
            children: 'цепочки агентов · контракты · маршруты · прогоны'
          }),
          jsx('button', {
            type: 'button',
            className: 'ml-auto rounded px-2 py-0.5 text-(--ui-text-tertiary) hover:text-foreground',
            onClick: reloadFrame,
            children: 'Обновить'
          })
        ]
      }),
      jsx('div', {
        className: 'relative min-h-0 flex-1',
        children: jsx(SandboxedFrame, {
          key: generation,
          src,
          title: 'FlowForge',
          className: 'h-full w-full border-0',
          sandbox: 'allow-scripts allow-downloads allow-forms'
        })
      })
    ]
  })
}

// The slot is scoped to the composer's own session, including tiled conversations.
const CHIPS = {done: '✓', waiting: '?', running: '●', failed: '!', cancelled: '×'}
const STATUS = {done: 'Готово', waiting: 'Нужен ответ', running: 'В работе', failed: 'Ошибка', cancelled: 'Отменён'}
const buttonStyle = {border: '1px solid currentColor', borderRadius: 6, padding: '4px 9px', cursor: 'pointer'}
const clickButton = (text, fn, disabled, primary=false) => jsx('button', {
  type: 'button', onClick: fn, disabled, style: {...buttonStyle, opacity: disabled ? .5 : 1,
    color: primary ? 'var(--ui-text-primary)' : 'inherit', fontWeight: primary ? 600 : 400},
  children: text
}, text)

function ChatCard({run, refresh, hide}) {
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [selected, select] = useState(null)
  const [detail, setDetail] = useState(null)
  const step = run.steps.find(s => s.index === selected)
  useEffect(() => {
    let alive = true
    setDetail(null)
    if (!step) return
    Promise.resolve().then(() => relay.ctx.rest('/runs/' + encodeURIComponent(run.id), {method:'GET'}))
      .then(data => { if (alive) setDetail(data.run.steps.find(s => s.index === selected)) })
      .catch(() => { if (alive) setDetail({error:'Не удалось получить данные шага'}) })
    return () => { alive = false }
  }, [run.id, selected, step?.status])
  const pending = run.pending
  const input = pending?.input || {}
  const current = run.steps.at(-1)
  const permission = pending?.mode === 'permission'
  const approval = pending?.mode === 'approval'
  const finished = !['running','waiting'].includes(run.status)
  const act = async (action, answer) => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await relay.ctx.rest('/runs/' + encodeURIComponent(run.id) + '/' + action, {
        method: 'POST', body: answer ? {answer,stepIndex:pending.stepIndex} : {}
      })
      setComment('')
      refresh()
    } catch (problem) {
      setError(String(problem.message || problem).slice(-300))
    } finally { setBusy(false) }
  }
  const picked = permission ? input.plan || input.task || input.text : approval ? input.result : input.questions
  const preview = run.error || (run.status === 'done' ? (run.result?.answer || run.result?.text || JSON.stringify(run.result)) : '')
  const description = pending ? (pending.mode === 'comment' && picked ? picked : [pending.prompt, picked].filter(Boolean).join('\n')) : preview
  const actions = []
  if (pending && (permission || approval)) {
    actions.push(clickButton(permission ? 'Разрешить один раз' : 'Согласовать',
      () => act('answer', {approved:true,comment}), busy, true))
    if (approval) actions.push(clickButton('На доработку', () => act('answer',{approved:false,comment}), busy))
  } else if (pending) {
    actions.push(clickButton('Ответить', () => act('answer',{answer:comment}), busy || !comment.trim(), true))
  }
  if (run.status === 'failed') actions.push(clickButton('Повторить шаг', () => act('retry'), busy))
  if (!finished) actions.push(clickButton('Отменить прогон', () => act('cancel'), busy))
  else actions.push(clickButton('Скрыть', hide, false))
  return jsx('section', {
    'aria-label':'FlowForge ' + run.id,
    style:{padding:'9px 12px', border:'1px solid var(--ui-stroke-tertiary)', borderRadius:10,
      fontSize:12, background:'var(--ui-bg-secondary)', color:'var(--ui-text-secondary)', overflowWrap:'anywhere'},
    children:[
      jsx('div',{style:{display:'flex',gap:8,flexWrap:'wrap',alignItems:'center'},children:[
        jsx('strong',{children:'FlowForge · ' + run.flowName}),
        jsx('span',{children:STATUS[run.status] + (current && !finished ? ' · ' + current.node : '')}),
        jsx('code',{style:{marginLeft:'auto',fontSize:10},children:run.id})
      ]}),
      jsx('div',{style:{display:'flex',gap:5,flexWrap:'wrap',margin:'6px 0'},children:run.steps.map(s =>
        jsx('button',{type:'button', 'aria-pressed':s.index === selected, onClick:()=>select(selected === s.index ? null : s.index), title:[s.model, s.durationMs && (s.durationMs/1000).toFixed(1)+' с',s.route?.to && '→ '+s.route.to].filter(Boolean).join(' · '),
          style:{padding:'2px 6px',color:'inherit',cursor:'pointer',borderRadius:5,background:'var(--ui-bg-tertiary)',border:selected === s.index || s.status==='running'?'1px solid currentColor':'1px solid transparent',fontWeight:s.status==='running'?700:400},
          children:(CHIPS[s.status] || '') + ' ' + s.index + '. ' + s.node + (s.resumed ? ' ↶' : '')}, s.index))}),
      step && jsx('div',{style:{maxHeight:165,overflow:'auto',margin:'6px 0'},children:[
        jsx('strong',{children:[step.node,step.model,step.resumed && 'продолжение сессии',
          step.durationMs && (step.durationMs/1000).toFixed(1)+' с',
          detail?.tokens?.input && 'кэш '+detail.tokens.cache_read+'/'+detail.tokens.input,
          step.route?.to && '→ '+step.route.to].filter(Boolean).join(' · ')}),
        jsx('pre',{style:{whiteSpace:'pre-wrap',fontSize:12,margin:'4px 0'},children:detail ?
          JSON.stringify({'Вход':detail.input,'Выход':detail.output ?? undefined,'Ошибка':detail.error || undefined},null,2) : 'Загрузка…'})
      ]}),
      description && jsx('div',{style:{whiteSpace:'pre-wrap',margin:'6px 0',maxHeight:145,overflowY:'auto'},children:String(description)}),
      pending && jsx('details',{children:[jsx('summary',{style:{cursor:'pointer'},children:'Данные шага'}),
        jsx('pre',{style:{maxHeight:140,whiteSpace:'pre-wrap',overflow:'auto'},children:JSON.stringify(input,null,2)})]}),
      pending && !permission && jsx('textarea',{placeholder:approval?'Комментарий к решению':'Ответ на вопрос',rows:2,
        value:comment,onChange:e=>setComment(e.target.value),onKeyDown:e=>e.stopPropagation(),
        style:{width:'100%',resize:'vertical',border:'1px solid var(--ui-stroke-tertiary)',borderRadius:6,padding:6,margin:'5px 0'}}),
      error && jsx('div',{role:'alert',children:error}),
      jsx('div',{style:{display:'flex',gap:6,flexWrap:'wrap',marginTop:5},children:actions})
    ]
  })
}

function SessionRuns({sid,stored}) {
  const [runs,setRuns] = useState([])
  const [stale,setStale] = useState(false)
  const [hidden,setHidden] = useState([])
  const [generation,setGeneration] = useState(0)
  useEffect(()=>{
    if (!sid && !stored) return
    let disposed = false, timer
    async function poll() {
      let delay = 4500
      try {
        const response = await relay.ctx.rest('/chat?session='+encodeURIComponent(sid || '')+'&stored='+encodeURIComponent(stored || ''),{method:'GET'})
        if (disposed) return
        setRuns(response.runs || [])
        setStale(false)
        if (response.runs?.some(r=>r.status==='running')) delay=1100
      } catch {
        if (!disposed) setStale(true)
        delay = 12000
      }
      if (!disposed) timer=setTimeout(poll,delay)
    }
    poll()
    return ()=>{disposed=true;clearTimeout(timer)}
  },[sid,stored,generation])
  const visible = runs.filter(r=>!hidden.includes(r.id))
  if (!visible.length) return null
  return jsx('div',{style:{maxHeight:'42vh',overflowY:'auto',marginBottom:6},children:[
    stale && jsx('small',{children:'FlowForge · нет связи, показаны последние данные'}),
    ...visible.map(run=>jsx(ChatCard,{run,refresh:()=>setGeneration(n=>n+1),hide:()=>setHidden(old=>[...old,run.id])},
      run.id + '/' + (run.pending?.stepIndex || 0)))
  ]})
}

function ChatRuns() {
  const {sessionId,storedSessionId} = useComposerSession()
  if (!sessionId && !storedSessionId) return null
  return jsx(SessionRuns,{sid:sessionId,stored:storedSessionId},JSON.stringify([sessionId,storedSessionId]))
}

function flowMention(draft) {
  if (draft.attachments?.length) return draft
  // Hermes' rich editor serializes handles containing '/' as file chips on paste.
  const text = (draft.text || '').replace(/^\s*@file:`(flow\/[a-z][a-z0-9_-]{0,59})`(?=\s)/i, '@$1')
  const m = /^\s*@flow\/([a-z][a-z0-9_-]{0,59})\s+([\s\S]+)$/i.exec(text)
  if (!m || !m[2].trim()) return draft
  return {...draft,text:'/flow run '+m[1].toLowerCase()+' '+m[2].trim()}
}

export default {
  id: ID,
  name: 'FlowForge',
  defaultEnabled: true,
  register(ctx) {
    relay.ctx = ctx

    let commands = []
    const refresh = () => Promise.resolve().then(() => ctx.rest('/flows', {method:'GET'}))
      .then(data => { commands = data.flows || [] }).catch(() => { commands = [] })
    refresh()
    const refreshTimer = setInterval(refresh, 60000)
    ctx.onDispose?.(() => clearInterval(refreshTimer))
    ctx.registerMany([
      { id:'chat-runs', area:COMPOSER_AREAS.top, render:()=>jsx(ChatRuns,{}) },
      { id:'chat-flow', area:COMPOSER_AREAS.middleware, data:{handler:flowMention} },
      { id:'chat-complete', area:COMPOSER_AREAS.atCompletions, data:{provide:query=>commands
        .filter(f=>f.command && ('flow/'+f.command).includes(String(query || '').toLowerCase()))
        .slice(0,8).map(f=>({insert:'@flow/'+f.command,meta:'FlowForge · '+f.name}))} },
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => jsx(FlowForgePage, {}) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: PATH, label: 'FlowForge', codicon: 'plug' } },
      {
        id: 'open',
        area: PALETTE_AREA,
        data: {
          id: 'flowforge.open',
          label: 'FlowForge: цепочки агентов',
          keywords: ['flow', 'pipeline', 'chain', 'цепочка'],
          run: () => host.navigate(PATH)
        }
      }
    ])
  }
}
