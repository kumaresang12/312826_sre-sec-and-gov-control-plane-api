/**
 * Swagger UI initialization script.
 * External file to comply with CSP (Content Security Policy) - no inline scripts.
 */
window.addEventListener('DOMContentLoaded', function() {
    const ui = SwaggerUIBundle({
        url: 'openapi.yaml',
        dom_id: '#swagger-ui',
        layout: 'BaseLayout',
        deepLinking: true,
        showExtensions: true,
        showCommonExtensions: true,
        presets: [SwaggerUIBundle.presets.apis],
    });
});
