/**
 * Global debug logger - only logs when window.__DEBUG__ is true (set from Flask config).
 * Use debugLogger.log/warn/info for debug output; use debugLogger.error or console.error for real errors.
 * In production __DEBUG__ is false, so log/warn/info are no-ops.
 */
(function () {
    'use strict';
    var enabled = window.__DEBUG__ === true;
    var noop = function () {};
    window.debugLogger = {
        log: enabled ? function () { console.log.apply(console, arguments); } : noop,
        warn: enabled ? function () { console.warn.apply(console, arguments); } : noop,
        info: enabled ? function () { console.info.apply(console, arguments); } : noop,
        error: function () { console.error.apply(console, arguments); }
    };
})();
