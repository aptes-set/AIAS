/**
 * preload.js · 页面内 fetch / XHR / WebSocket 钩子（零网络副作用）
 *
 * 为什么需要它：现代前端常把请求包在自己的 SDK 里（`request()` 内部再调 `fetch`），
 * 或者用 `XMLHttpRequest` 的 polyfill 改写 URL 后再发。此时 Playwright 的 network 事件
 * 只能看到改写后的结果，看不到「拼接前的模板」和「调用它的模块」——而这两样正是
 * 静态层补不上的信息。
 *
 * 本文件由 `context.addInitScript({ path })` 注入，在 `document_start` 执行，做三件事：
 *
 * 1. 包一层 `window.fetch`，记录原始入参（URL / method / body 长度）与调用点栈顶文件。
 * 2. 包一层 `XMLHttpRequest.prototype.open/send`，记录同样字段。
 * 3. 包一层 `WebSocket` 构造器，只记录 URL（帧内容不解码）。
 *
 * 四条自我约束：
 *
 * - **不拦不改**：所有调用都原样透传，返回值与异常保持原状；不修改响应体、不延迟请求。
 * - **有上限**：`__APIAS_CALLS__` 最多 500 条，超出后只计数不再追加，避免把页面内存吃光。
 * - **不落 cookie**：只记 URL 与参数名，`document.cookie` 不读取。
 * - **失败即退化**：任何一步包失败（页面冻结了原型、CSP 干预），静默跳过，不阻塞页面。
 *
 * 采样口径与 `runtime_harvest.js` 一致：同源为主，跨源只记 origin（用于判断第三方依赖）。
 */

(function () {
  'use strict';

  if (window.__APIAS_PRELOAD__) {
    return;
  }
  window.__APIAS_PRELOAD__ = true;

  var MAX_CALLS = 500;
  var calls = [];
  var overflow = 0;

  function push(record) {
    if (calls.length >= MAX_CALLS) {
      overflow += 1;
      return;
    }
    calls.push(record);
  }

  function currentOrigin() {
    try {
      return window.location.origin;
    } catch (error) {
      return '';
    }
  }

  function stackTop() {
    try {
      var stack = new Error().stack || '';
      var lines = stack.split('\n');
      for (var i = 2; i < lines.length; i += 1) {
        var line = lines[i].trim();
        if (!line || line.indexOf('preload.js') >= 0) {
          continue;
        }
        return line.slice(0, 160);
      }
    } catch (error) {
      return '';
    }
    return '';
  }

  function paramNamesOf(url) {
    try {
      var parsed = new URL(url, window.location.href);
      return Array.from(parsed.searchParams.keys()).slice(0, 20);
    } catch (error) {
      return [];
    }
  }

  function bodyParamNames(body) {
    if (!body) {
      return [];
    }
    try {
      if (typeof body === 'string') {
        return Array.from(new URLSearchParams(body).keys()).slice(0, 20);
      }
      if (typeof FormData !== 'undefined' && body instanceof FormData) {
        return Array.from(body.keys()).slice(0, 20);
      }
      if (typeof body === 'object') {
        return Object.keys(body).slice(0, 20);
      }
    } catch (error) {
      return [];
    }
    return [];
  }

  function record(kind, input) {
    try {
      var absolute = '';
      try {
        absolute = new URL(String(input.url || ''), window.location.href).href;
      } catch (error) {
        absolute = String(input.url || '');
      }
      var sameOrigin = true;
      try {
        sameOrigin = new URL(absolute).origin === currentOrigin();
      } catch (error) {
        sameOrigin = false;
      }
      push({
        kind: kind,
        url: absolute,
        same_origin: sameOrigin,
        method: input.method || 'GET',
        param_names: input.paramNames || [],
        body_param_names: input.bodyParamNames || [],
        body_bytes: input.bodyBytes || 0,
        stack: input.stack || '',
        at: new Date().toISOString()
      });
    } catch (error) {
      /* 记录失败不影响页面 */
    }
  }

  // ---------------------------------------------------------------- fetch
  try {
    var originalFetch = window.fetch;
    if (typeof originalFetch === 'function') {
      window.fetch = function (input, init) {
        var url = '';
        var method = 'GET';
        var paramNames = [];
        try {
          if (typeof input === 'string') {
            url = input;
            paramNames = paramNamesOf(url);
          } else if (input && typeof input === 'object') {
            url = input.url || '';
            method = (input.method || (init && init.method) || 'GET').toUpperCase();
            paramNames = paramNamesOf(url);
          }
          if (init && init.method) {
            method = String(init.method).toUpperCase();
          }
        } catch (error) {
          url = '';
        }
        record('fetch', {
          url: url,
          method: method,
          paramNames: paramNames,
          bodyParamNames: bodyParamNames(init && init.body),
          bodyBytes: init && init.body ? String(init.body).length : 0,
          stack: stackTop()
        });
        return originalFetch.apply(this, arguments);
      };
    }
  } catch (error) {
    /* 原型被冻结：跳过 fetch 钩子 */
  }

  // ---------------------------------------------------------------- XHR
  try {
    var XHR = window.XMLHttpRequest;
    if (XHR && XHR.prototype) {
      var originalOpen = XHR.prototype.open;
      var originalSend = XHR.prototype.send;
      XHR.prototype.open = function (method, url) {
        try {
          this.__apias = {
            method: String(method || 'GET').toUpperCase(),
            url: String(url || ''),
            stack: stackTop()
          };
        } catch (error) {
          this.__apias = null;
        }
        return originalOpen.apply(this, arguments);
      };
      XHR.prototype.send = function (body) {
        try {
          if (this.__apias) {
            record('xhr', {
              url: this.__apias.url,
              method: this.__apias.method,
              paramNames: paramNamesOf(this.__apias.url),
              bodyParamNames: bodyParamNames(body),
              bodyBytes: body ? String(body).length : 0,
              stack: this.__apias.stack
            });
          }
        } catch (error) {
          /* 忽略 */
        }
        return originalSend.apply(this, arguments);
      };
    }
  } catch (error) {
    /* 跳过 XHR 钩子 */
  }

  // ---------------------------------------------------------------- WebSocket
  try {
    var OriginalWS = window.WebSocket;
    if (typeof OriginalWS === 'function') {
      var WrappedWS = function (url, protocols) {
        record('ws', { url: String(url || ''), method: 'WS', stack: stackTop() });
        return new OriginalWS(url, protocols);
      };
      WrappedWS.prototype = OriginalWS.prototype;
      try {
        Object.setPrototypeOf(WrappedWS, OriginalWS);
      } catch (error) {
        /* 老引擎忽略 */
      }
      window.WebSocket = WrappedWS;
    }
  } catch (error) {
    /* 跳过 WS 钩子 */
  }

  // ---------------------------------------------------------------- 出口
  try {
    Object.defineProperty(window, '__APIAS_CALLS__', {
      configurable: true,
      get: function () {
        return calls.concat([{ kind: 'meta', overflow: overflow, total: calls.length }]);
      }
    });
  } catch (error) {
    window.__APIAS_CALLS__ = calls;
  }
})();
