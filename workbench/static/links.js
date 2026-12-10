'use strict';
(function (root) {
  // Turn a stored repo URL (https, git@host:path or ssh://) into a GitHub web URL (BENCH-120).
  const GITHUB_REPO = /^(?:https?:\/\/(?:www\.)?github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)([^/\s]+\/[^/\s]+?)(?:\.git)?\/?$/;

  function repoWebUrl(repoUrl) {
    const text = String(repoUrl || '').trim();
    const match = text.match(GITHUB_REPO);
    if (match) return 'https://github.com/' + match[1];
    if (/^https?:\/\//.test(text)) return text;
    return '';
  }

  // Commit page for a GitHub repo; empty when the repo is not on GitHub.
  function commitUrl(repoUrl, sha) {
    const match = String(repoUrl || '').trim().match(GITHUB_REPO);
    if (!match || !sha) return '';
    return 'https://github.com/' + match[1] + '/commit/' + encodeURIComponent(sha);
  }

  const api = { repoWebUrl, commitUrl };
  root.WorkbenchLinks = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
