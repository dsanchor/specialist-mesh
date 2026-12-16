# Specialist Mesh Chat UI

React + TypeScript chat experience for the `specialist-mesh` Hosted Agent. The visual system follows
the Airtable design analysis: white editorial canvas, restrained dark type, 12px surfaces, thin
hairlines, and coral/forest/cream product cards.

The browser never receives an Azure token. Express is the backend-for-frontend:

```text
Browser -> /api/chat -> Container App Managed Identity -> Foundry Hosted Agent
```

## Features

- Persistent conversations in browser local storage.
- Streaming Responses API output.
- Markdown and GFM rendering.
- Copy, retry, stop, and new-conversation actions.
- Domain starter prompts for products, KYC, Billing, IAM, and support.
- Responsive sidebar and capability rail.
- Mock mode for local UI development.
- Input limits, SSE handling, Helmet headers, and rate limiting.

## Local development

```bash
npm install
npm run dev
```

`npm run dev` starts:

- React/Vite on port 5173;
- the BFF on port 8080 in mock mode.

Open `http://localhost:5173`.

To call a deployed Foundry agent locally, copy `.env.example` to `.env` and start:

```bash
npm run dev:server
```

Set `FOUNDRY_PROJECT_ENDPOINT` and `MOCK_AGENT=false` in `.env`. Vite itself is not needed for this
command; browse the server at `http://localhost:8080` after a production build exists.

The server uses `DefaultAzureCredential`. Sign in with `az login` locally. In Azure, assign a
system-assigned Managed Identity and the `Foundry Agent Consumer` role on the Foundry project.

## Validation

```bash
npm run lint
npm test
npm run build
```

## Container image

The image is built and published by
[web-image.yml](../.github/workflows/web-image.yml):

```text
ghcr.io/dsanchor/specialist-mesh/chat-ui
```

Tags include `latest`, `sha-<commit>`, and branch tags. The package is public; private GHCR
credentials are only needed if package visibility changes.
