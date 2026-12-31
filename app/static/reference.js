'use strict';

const consoleRoot = document.getElementById('swagger-ui');
if (consoleRoot) {
  SwaggerUIBundle({
    url: '/openapi.json',
    dom_id: '#swagger-ui',
    deepLinking: false,
    validatorUrl: null,
    defaultModelsExpandDepth: -1,
    oauth2RedirectUrl: location.origin + '/docs/oauth2-redirect',
    presets: [SwaggerUIBundle.presets.apis, SwaggerUIBundle.SwaggerUIStandalonePreset]
  });
} else {
  // Include the visible HTTP method in the operation name for voice control.
  const reference=document.getElementById('reference');
  const nameOperations=()=>{
    for (const item of reference.querySelectorAll('[role=menuitem][data-item-id^="operation/"]')) {
      item.removeAttribute('aria-label');
    }
  };
  new MutationObserver(nameOperations).observe(reference,{childList:true,subtree:true});
  Redoc.init('/openapi.json', {
    hideDownloadButton: true,
    theme: {
      colors: { primary: { main: '#142637' } },
      typography: { fontFamily: '"IBM Plex Sans", sans-serif', headings: { fontFamily: '"Barlow Condensed", sans-serif', fontWeight: '700' } },
      rightPanel: { backgroundColor: '#17283e' }
    }
  }, reference, nameOperations);
}
