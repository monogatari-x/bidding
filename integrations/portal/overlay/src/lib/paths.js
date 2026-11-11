import { base } from '$app/paths';
export function appPath(path) {
 if (path === base || path === base + '/') return '/';
 return base && path.startsWith(base + '/') ? path.slice(base.length) : path;
}
