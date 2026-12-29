// Adds a header to every request to this server's own /api/*. With the login on, the server wants it: the
// browser sends the password by itself, also when another site causes the request, but no other site can
// set this header. Wrapping fetch covers the map tiles and calls added later. Must load first.
(() => {
  const plainFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const isRequest = input instanceof Request;
    const url = new URL(isRequest ? input.url : input, location.href);
    if (url.origin !== location.origin || !url.pathname.startsWith('/api/')) return plainFetch(input, init);
    const headers = new Headers(init?.headers ?? (isRequest ? input.headers : undefined));
    headers.set('X-OpenOSINT-Request', '1');
    return plainFetch(input, { ...init, headers });
  };
})();
