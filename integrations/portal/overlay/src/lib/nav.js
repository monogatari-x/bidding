// 子路径部署兼容层（客户服务器挂在 /apps/workbench/ 下）
// OpenWebUI 原代码假设应用在站点根路径，`goto('/x')` 不会自动带 base。
// 本模块统一包装：调用方只需把 `$app/navigation` 的导入改到 `$lib/nav`。
export * from '$app/navigation';

import { goto as _goto } from '$app/navigation';
import { base } from '$app/paths';

/** 给根相对路径补上 base 前缀 */
export function withBase(url) {
	if (typeof url !== 'string' || !base) return url;
	if (!url.startsWith('/') || url.startsWith('//')) return url;
	if (/^\/apps(?:[/?#]|$)/.test(url)) return url;
	if (url === base || url.startsWith(base + '/') || url.startsWith(base + '?') || url.startsWith(base + '#')) return url;
	return base + url;
}

export function goto(url, opts) {
	if (url instanceof URL) return _goto(url, opts);
	return _goto(withBase(url), opts);
}
