'use strict';
(function (root) {
  const ARTIFACT_REF = /^artifact:(ART-[0-9A-F]{12})$/i;
  const ARTIFACT_PATH = /^\/api\/artifacts\/(ART-[0-9A-F]{12})\/(?:view|download)$/i;

  function artifactId(source) {
    const text = String(source || '').trim();
    const match = text.match(ARTIFACT_REF) || text.match(ARTIFACT_PATH);
    return match ? match[1].toUpperCase() : '';
  }

  function viewUrl(id) {
    return '/api/artifacts/' + encodeURIComponent(id) + '/view';
  }

  function isHttpUrl(text) {
    try {
      return ['http:', 'https:'].includes(new URL(text).protocol);
    } catch {
      return false;
    }
  }

  function picture(doc, alt, source) {
    const id = artifactId(source);
    if (id) {
      const link = doc.createElement('a');
      link.className = 'markdown-picture';
      link.href = viewUrl(id);
      link.target = '_blank';
      link.rel = 'noopener';
      link.title = alt ? alt + ' (open full size)' : 'Open full size';
      const image = doc.createElement('img');
      image.src = viewUrl(id);
      image.alt = alt;
      image.loading = 'lazy';
      image.decoding = 'async';
      link.append(image);
      return link;
    }
    if (isHttpUrl(source)) {
      const link = doc.createElement('a');
      link.textContent = alt || source;
      link.href = source;
      link.target = '_blank';
      link.rel = 'noreferrer noopener';
      return link;
    }
    return doc.createTextNode('![' + alt + '](' + source + ')');
  }

  const api = { artifactId, viewUrl, picture };
  root.WorkbenchPictures = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
