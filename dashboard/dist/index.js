/* FlowForge — dashboard tab.
 *
 * The builder document is fetched as JSON (`/api/plugins/flowforge/document`) with the
 * dashboard's own session (SDK.fetchJSON injects it), embedded in a sandboxed frame, and
 * the frame's API calls are relayed here — the same protocol the desktop page uses, because
 * the frame has an opaque origin and cannot call the backend itself.
 *
 * Plain IIFE, no build step: React comes from window.__HERMES_PLUGIN_SDK__.
 */
(function () {
  'use strict';

  var SDK = window.__HERMES_PLUGIN_SDK__;
  var React = SDK.React;
  var h = React.createElement;
  var useCallback = SDK.hooks.useCallback;
  var useEffect = SDK.hooks.useEffect;
  var useRef = SDK.hooks.useRef;
  var useState = SDK.hooks.useState;

  var API = '/api/plugins/flowforge';
  var relay = { token: null };

  window.addEventListener('message', function (event) {
    var data = event.data || {};
    if (data.type !== 'ff-api' || !relay.token || data.token !== relay.token) return;
    var frame = event.source;
    var answer = function (ok, payload) {
      try {
        frame.postMessage(
          ok
            ? { type: 'ff-api-result', token: relay.token, id: data.id, ok: true, data: payload }
            : { type: 'ff-api-result', token: relay.token, id: data.id, ok: false, error: String(payload || 'Ошибка') },
          '*'
        );
      } catch (error) {
        /* frame gone */
      }
    };
    Promise.resolve()
      .then(function () {
        return SDK.fetchJSON(API + data.path, {
          method: data.method || 'GET',
          headers: data.body ? { 'content-type': 'application/json' } : undefined,
          body: data.body ? JSON.stringify(data.body) : undefined
        });
      })
      .then(function (result) { answer(true, result); })
      .catch(function (error) { answer(false, (error && error.message) || error); });
  });

  function FlowForgeTab() {
    var htmlState = useState('');
    var html = htmlState[0];
    var setHtml = htmlState[1];
    var errorState = useState('');
    var error = errorState[0];
    var setError = errorState[1];
    var tokenState = useState('');
    var token = tokenState[0];
    var setToken = tokenState[1];
    var frameRef = useRef(null);

    var load = useCallback(function () {
      setError('');
      SDK.fetchJSON(API + '/document')
        .then(function (doc) { setHtml(doc.html); setToken(Math.random().toString(36).slice(2)); })
        .catch(function (problem) { setError((problem && problem.message) || 'Не удалось загрузить UI плагина'); });
    }, []);

    useEffect(function () { load(); }, [load]);

    useEffect(function () {
      relay.token = token || null;
      return function () { relay.token = null; };
    }, [token]);

    var src = html
      ? 'data:text/html;charset=utf-8,' + encodeURIComponent(html.replace('"__FF_TOKEN__"', function () { return JSON.stringify(token); }))
      : '';

    return h(
      'div',
      { className: 'flex h-[calc(100vh-4rem)] w-full flex-col gap-2' },
      h(
        'div',
        { className: 'flex items-center gap-2 text-sm' },
        h('span', { className: 'font-medium' }, 'FlowForge'),
        h('span', { className: 'text-xs text-muted-foreground' }, 'цепочки агентов · контракты · маршруты · прогоны'),
        h('button', { type: 'button', className: 'ml-auto text-xs text-muted-foreground', onClick: load }, 'Обновить')
      ),
      error
        ? h('div', { className: 'text-sm text-muted-foreground' }, error)
        : src
          ? h('iframe', {
              key: token,
              ref: frameRef,
              src: src,
              title: 'FlowForge',
              sandbox: 'allow-scripts allow-downloads allow-forms',
              className: 'min-h-0 w-full flex-1 rounded-md border border-border bg-background',
              style: { minHeight: '70vh' }
            })
          : h('div', { className: 'text-sm text-muted-foreground' }, 'Загрузка…')
    );
  }

  window.__HERMES_PLUGINS__.register('flowforge', FlowForgeTab);
})();
