// Cloudflare Worker - Déclenche GitHub Actions workflow toutes les 2 heures
// Déploiement : Cloudflare Dashboard > Workers > Create Worker > Paste this code
// Cron trigger : 0 */2 * * * (toutes les 2 heures)

export default {
  async scheduled(event, env, ctx) {
    const GITHUB_REPO = 'wbentaala/autohero-notifier';
    const WORKFLOW_FILE = 'daily-cars.yml';
    const GITHUB_TOKEN = env.GITHUB_TOKEN; // À configurer dans Worker Settings > Variables
    
    if (!GITHUB_TOKEN) {
      console.error('GITHUB_TOKEN manquant dans les variables d\'environnement');
      return new Response('GITHUB_TOKEN missing', { status: 500 });
    }

    const url = `https://api.github.com/repos/${GITHUB_REPO}/actions/workflows/daily-cars.yml/dispatches`;
    
    try {
      const response = await fetch(url, {
        method: 'POST',
        headers: {
          'Authorization': `Bearer ${GITHUB_TOKEN}`,
          'Accept': 'application/vnd.github.v3+json',
          'Content-Type': 'application/json',
          'User-Agent': 'Cloudflare-Worker-Autohero'
        },
        body: JSON.stringify({
          ref: 'main',
          inputs: {
            max_pages: '3'
          }
        })
      });

      if (response.ok) {
        console.log(`Workflow déclenché avec succès: ${response.status}`);
        return new Response('Workflow dispatched successfully', { status: 200 });
      } else {
        const error = await response.text();
        console.error(`Erreur GitHub API: ${response.status} - ${error}`);
        return new Response(`GitHub API error: ${response.status}`, { status: 500 });
      }
    } catch (error) {
      console.error('Erreur worker:', error);
      return new Response('Worker error', { status: 500 });
    }
  },

  async fetch(request, env, ctx) {
    // Endpoint pour test manuel: https://your-worker.your-subdomain.workers.dev/
    if (request.method === 'POST') {
      return await this.scheduled(null, env, ctx);
    }
    return new Response('Cloudflare Worker for GitHub Actions dispatch. Use POST to trigger manually.', { status: 200 });
  }
};