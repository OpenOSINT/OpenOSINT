// The Node half of sitecustomize.py: loaded through NODE_OPTIONS=--require.
const fs = require("fs");
const net = require("net");
const dns = require("dns");

const LOG = process.env.OPENOSINT_TEST_GUARD_LOG;
const isLocal = (host) => !host || host === "localhost" || host === "::1" || /^127\./.test(host);

function refuse(what) {
  fs.appendFileSync(LOG, `${what} (node, pid ${process.pid})\n`);
  throw new Error(`blocked by the test guard: ${what}`);
}

if (LOG) {
  const connect = net.Socket.prototype.connect;
  net.Socket.prototype.connect = function (...args) {
    const first = Array.isArray(args[0]) ? args[0][0] : args[0];
    const host = first && typeof first === "object" ? first.host : args[1];
    if (typeof host === "string" && !isLocal(host)) refuse(`outbound connection to ${host}`);
    return connect.apply(this, args);
  };
  const lookup = dns.lookup;
  dns.lookup = (host, ...rest) => (isLocal(host) || net.isIP(host) ? lookup(host, ...rest) : refuse(`DNS lookup of ${host}`));
}
