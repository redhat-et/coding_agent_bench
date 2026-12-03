"""UI module for job submission and viewing."""

import json
import html

from coding_agent_bench.models import MODEL_REGISTRY
from coding_agent_bench.nebius_utils import RESOURCE_CONFIGS

NEBIUS_PREFIX = "nebius-"


def build_submit_form_html(
    models: list[str],
    agents: list[str],
    nebius_configs: list[str],
    nebius_enabled: bool,
) -> str:
    """Build the HTML for the job submission form."""

    # Define basic fields (always visible)
    basic_fields = _build_basic_fields_html(models, agents, nebius_configs, nebius_enabled)

    # Define optional/advanced fields
    advanced_fields = _build_advanced_fields_html(nebius_configs, nebius_enabled)
    validation_table = _build_model_gpu_validation_table_html()

    return f"""
<div id="submit-job-section" style="margin-bottom: 2rem; padding: 1rem; border: 1px solid #ddd; border-radius: 8px; background: #fafafa;">
    <h2 style="margin-top: 0;">Submit New Job</h2>
    <form id="job-form" onsubmit="return submitJob(event)">
        <!-- Basic Fields (always visible) -->
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 1rem;">
            {basic_fields}
        </div>

        <!-- Advanced Options Toggle -->
        <div style="margin-top: 1rem;">
            <button type="button" id="advanced-toggle" onclick="toggleAdvanced()" style="background: none; border: none; color: #0066cc; cursor: pointer; text-decoration: underline; padding: 0;">
                Show Advanced Options ▾
            </button>
        </div>

        <!-- Advanced Fields (hidden by default) -->
        <div id="advanced-fields" style="display: none; margin-top: 1rem; padding-top: 1rem; border-top: 1px solid #eee;">
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 1rem;">
                {advanced_fields}
            </div>
        </div>

        <!-- Submit Button -->
        <div style="margin-top: 1.5rem;">
            <button type="submit" id="submit-btn" style="background: #0066cc; color: white; border: none; padding: 0.75rem 1.5rem; border-radius: 4px; cursor: pointer; font-size: 1rem;">
                Submit Job
            </button>
            <span id="submit-status" style="margin-left: 1rem; font-style: italic;"></span>
        </div>

        {validation_table}
    </form>
</div>

<script>
const MODEL_OPTIONS = {json.dumps(models)};
const AGENT_OPTIONS = {json.dumps(agents)};
const NEBIUS_CONFIGS = {json.dumps(nebius_configs)};
const NEBIUS_ENABLED = {json.dumps(nebius_enabled)};
const NEBIUS_PREFIX = '{NEBIUS_PREFIX}';

function parseGitHubRepository(value) {{
    try {{
        const input = value.trim();
        let parts;
        if (input.includes('://')) {{
            const url = new URL(input);
            if (url.protocol !== 'https:' || url.hostname.toLowerCase() !== 'github.com' || url.port || url.username || url.password || url.search || url.hash) return null;
            parts = url.pathname.split('/').filter(Boolean);
        }} else {{
            parts = input.split('/');
        }}
        if (parts.length !== 2) return null;
        const repo = parts[1].replace(/\\.git$/i, '');
        if (!/^[A-Za-z0-9_.-]+$/.test(parts[0]) || !/^[A-Za-z0-9_.-]+$/.test(repo)) return null;
        return {{ owner: parts[0], repo }};
    }} catch (_) {{
        return null;
    }}
}}

function toggleAdvanced() {{
    const adv = document.getElementById('advanced-fields');
    const btn = document.getElementById('advanced-toggle');
    if (adv.style.display === 'none') {{
        adv.style.display = 'block';
        btn.textContent = 'Hide Advanced Options ▴';
    }} else {{
        adv.style.display = 'none';
        btn.textContent = 'Show Advanced Options ▾';
    }}
}}

function validateForm() {{
    const errors = [];
    const agent = document.getElementById('agent').value;
    const dataset = document.getElementById('dataset').value.trim();
    const githubRepo = document.getElementById('github_repo').value.trim();
    const modelName = document.getElementById('model_name').value;
    const serverUrl = document.getElementById('server_url').value.trim();
    const jobName = document.getElementById('job_name').value.trim();

    if (!agent) errors.push('Agent is required');
    if (!dataset && !githubRepo) errors.push('Enter a Harbor dataset or GitHub repository');
    if (githubRepo && !parseGitHubRepository(githubRepo)) errors.push('GitHub repository must be owner/repo or an HTTPS URL like https://github.com/owner/repo');
    if (!isPathSafeJobName(jobName)) errors.push('Job name must contain only letters, numbers, underscores, and hyphens');
    if (!modelName) errors.push('Model name is required');
    if (!serverUrl) errors.push('Server URL is required');

    // Validate server_url format
    if (serverUrl) {{
        if (!serverUrl.startsWith(NEBIUS_PREFIX) && !serverUrl.match(/^https?:\\/\\/[^\\s]+$/)) {{
            errors.push('Server URL must be a valid URL (http:// or https://)');
        }}
        if (serverUrl.startsWith(NEBIUS_PREFIX)) {{
            const config = serverUrl.substring(NEBIUS_PREFIX.length);
            if (NEBIUS_ENABLED && NEBIUS_CONFIGS.length > 0 && !NEBIUS_CONFIGS.includes(config)) {{
                errors.push('Unknown nebius resource config. Choose from: ' + NEBIUS_CONFIGS.join(', '));
            }}
            if (!NEBIUS_ENABLED) {{
                errors.push('Nebius is not enabled on this server');
            }}
        }}
    }}

    // Validate numeric fields
    const nConcurrent = document.getElementById('n_concurrent').value;
    if (nConcurrent && (isNaN(nConcurrent) || parseInt(nConcurrent) < 1)) {{
        errors.push('n_concurrent must be a positive integer');
    }}
    const nTasks = document.getElementById('n_tasks').value;
    if (nTasks && (isNaN(nTasks) || parseInt(nTasks) < 1)) {{
        errors.push('n_tasks must be a positive integer');
    }}
    const modelMaxLen = document.getElementById('model_max_len').value;
    if (modelMaxLen && (isNaN(modelMaxLen) || parseInt(modelMaxLen) < 1)) {{
        errors.push('model_max_len must be a positive integer');
    }}
    const maxRetries = document.getElementById('max_retries').value.trim();
    const parsedMaxRetries = Number(maxRetries);
    if (maxRetries && (!Number.isInteger(parsedMaxRetries) || parsedMaxRetries < 0)) {{
        errors.push('max_retries must be a non-negative integer');
    }}

    if (errors.length > 0) {{
        alert('Validation errors:\\n' + errors.join('\\n'));
        return false;
    }}
    return true;
}}

function sanitizeJobNamePart(value) {{
    return value.toLowerCase().replace(/[^a-z0-9_-]/g, '-');
}}

function isPathSafeJobName(value) {{
    return /^[a-zA-Z0-9_-]+$/.test(value);
}}

function updateJobNameWarning() {{
    const jobName = document.getElementById('job_name').value.trim();
    const warning = document.getElementById('job-name-warning');
    warning.textContent = jobName && !isPathSafeJobName(jobName)
        ? 'Job name must contain only letters, numbers, underscores, and hyphens.'
        : '';
}}

let jobNameManuallyEdited = false;

function updateJobName() {{
    const jobNameInput = document.getElementById('job_name');
    if (jobNameManuallyEdited && jobNameInput.value.trim()) return;

    const modelName = document.getElementById('model_name').value;
    const githubRepository = parseGitHubRepository(document.getElementById('github_repo').value || '');
    const dataset = githubRepository
        ? `${{githubRepository.owner}}-${{githubRepository.repo}}`
        : document.getElementById('dataset').value.trim();
    const agent = document.getElementById('agent').value;
    const jobName = [modelName, dataset, agent].map(sanitizeJobNamePart).join('-');
    jobNameInput.value = jobName;
    updateJobNameWarning();
}}

function parseKeyValueLines(fieldId) {{
    // Values may themselves contain commas (e.g. JSON), so only newlines separate entries.
    return document.getElementById(fieldId).value
        .split(/\\r?\\n/)
        .map((line) => line.trim())
        .filter(Boolean);
}}

function parseListField(fieldId) {{
    // Hosts and error-type names never contain commas, so accept both separators.
    return document.getElementById(fieldId).value
        .split(/[\\n,]/)
        .map((item) => item.trim())
        .filter(Boolean);
}}

function syncSubagentRemoveButtons() {{
    const container = document.getElementById('opencode_subagents_container');
    if (!container || typeof container.querySelectorAll !== 'function') return;
    const entries = container.querySelectorAll('.subagent-entry');
    entries.forEach((entry) => {{
        const button = entry.querySelector('.subagent-remove');
        if (button) button.style.display = entries.length > 1 ? 'inline-block' : 'none';
    }});
}}

function removeSubagentEntry(button) {{
    const entry = button.closest('.subagent-entry');
    if (!entry) return;
    const container = document.getElementById('opencode_subagents_container');
    if (container.querySelectorAll('.subagent-entry').length > 1) {{
        entry.remove();
    }} else {{
        const textarea = entry.querySelector('.subagent-markdown');
        if (textarea) textarea.value = '';
    }}
    syncSubagentRemoveButtons();
}}

function createSubagentEntry(value) {{
    const container = document.getElementById('opencode_subagents_container');
    const wrapper = document.createElement('div');
    wrapper.className = 'subagent-entry';
    wrapper.style.marginBottom = '0.5rem';
    const textarea = document.createElement('textarea');
    textarea.className = 'subagent-markdown';
    textarea.rows = 6;
    textarea.style.cssText = 'width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: monospace;';
    textarea.placeholder = 'OpenCode subagent markdown with YAML frontmatter (name, description, mode: subagent).';
    if (value) textarea.value = value;
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'subagent-remove';
    remove.textContent = 'Remove subagent';
    remove.style.cssText = 'margin-top: 0.25rem;';
    remove.addEventListener('click', () => removeSubagentEntry(remove));
    wrapper.appendChild(textarea);
    wrapper.appendChild(remove);
    container.appendChild(wrapper);
    return textarea;
}}

function addSubagentEntry() {{
    createSubagentEntry('').focus();
    syncSubagentRemoveButtons();
}}

function syncProviderRemoveButtons() {{
    const container = document.getElementById('opencode_providers_container');
    if (!container || typeof container.querySelectorAll !== 'function') return;
    const entries = container.querySelectorAll('.provider-entry');
    entries.forEach((entry) => {{
        const button = entry.querySelector('.provider-remove');
        if (button) button.style.display = entries.length > 1 ? 'inline-block' : 'none';
    }});
}}

function removeProviderEntry(button) {{
    const entry = button.closest('.provider-entry');
    if (!entry) return;
    const container = document.getElementById('opencode_providers_container');
    if (container.querySelectorAll('.provider-entry').length > 1) {{
        entry.remove();
    }} else {{
        const textarea = entry.querySelector('.subagent-provider-json');
        if (textarea) textarea.value = '';
    }}
    syncProviderRemoveButtons();
}}

function createProviderEntry(value) {{
    const container = document.getElementById('opencode_providers_container');
    const wrapper = document.createElement('div');
    wrapper.className = 'provider-entry';
    wrapper.style.marginBottom = '0.5rem';
    const textarea = document.createElement('textarea');
    textarea.className = 'subagent-provider-json';
    textarea.rows = 6;
    textarea.style.cssText = 'width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: monospace;';
    textarea.placeholder = '{{"my-provider":{{"npm":"@ai-sdk/openai-compatible","options":{{"baseURL":"https://...","apiKey":"{{env:MY_PROVIDER_API_KEY}}"}},"models":{{"my-model":{{}}}}}}}}';
    if (value) textarea.value = value;
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'provider-remove';
    remove.textContent = 'Remove provider';
    remove.style.cssText = 'margin-top: 0.25rem;';
    remove.addEventListener('click', () => removeProviderEntry(remove));
    wrapper.appendChild(textarea);
    wrapper.appendChild(remove);
    container.appendChild(wrapper);
    return textarea;
}}

function addProviderEntry() {{
    createProviderEntry('').focus();
    syncProviderRemoveButtons();
}}

function parseProviderEntry(raw) {{
    try {{
        return JSON.parse(raw);
    }} catch (error) {{
        throw new Error(
            'Subagent provider JSON is invalid: ' + error.message
        );
    }}
}}

async function submitJob(event) {{
    event.preventDefault();
    updateJobName();
    if (!validateForm()) return false;

    const btn = document.getElementById('submit-btn');
    const status = document.getElementById('submit-status');
    btn.disabled = true;
    btn.textContent = 'Submitting...';
    status.textContent = '';
    status.style.color = '#666';
    const githubTokenInput = document.getElementById('github_token');
    const modelApiKeyInput = document.getElementById('model_api_key');
    const headers = {{ 'Content-Type': 'application/json' }};

    try {{
        const apiKey = localStorage.getItem('coding_agent_bench_api_key');
        if (!apiKey) throw new Error('Set the queue API key before submitting a job.');
        while (true) {{
            const lookupPromise = concurrencyLookupPromise;
            await lookupPromise;
            if (lookupPromise === concurrencyLookupPromise) break;
        }}
        const githubRepoValue = document.getElementById('github_repo').value.trim();
        const githubRef = document.getElementById('github_ref').value.trim();
        const githubSubdirectory = document.getElementById('github_subdirectory').value.trim();
        const githubRepository = githubRepoValue ? parseGitHubRepository(githubRepoValue) : null;
        const githubRepositoryUrl = githubRepository
            ? `https://github.com/${{githubRepository.owner}}/${{githubRepository.repo}}`
            : null;
        let dataset = document.getElementById('dataset').value.trim();

        if (githubRepository) {{
            dataset = `github.com/${{githubRepository.owner}}/${{githubRepository.repo}}${{githubRef ? `@${{githubRef}}` : ''}}`;
            const githubToken = githubTokenInput.value.trim();
            if (githubToken) headers['X-GitHub-Token'] = githubToken;
        }}
        if (modelApiKeyInput.value) headers['X-Model-API-Key'] = modelApiKeyInput.value;
        modelApiKeyInput.value = '';
        githubTokenInput.value = '';
        headers['X-API-Key'] = apiKey;

        const formData = {{
            job_name: document.getElementById('job_name').value.trim(),
            agent: document.getElementById('agent').value,
            dataset,
            model_name: document.getElementById('model_name').value,
            server_url: document.getElementById('server_url').value.trim(),
            n_concurrent: parseInt(document.getElementById('n_concurrent').value) || 1,
        }};
        const skills = document.getElementById('skills').value
            .split(',')
            .map((skill) => skill.trim())
            .filter(Boolean);
        if (skills.length) formData.skills = skills;
        if (formData.agent === 'opencode') {{
            const subagents = [];
            document.querySelectorAll('#opencode_subagents_container .subagent-markdown').forEach((el) => {{
                const value = el.value.trim();
                if (value) subagents.push(value);
            }});
            if (subagents.length) formData.subagents = subagents;

            const subagentPolicy = document.getElementById('opencode_subagent_policy').value.trim();
            if (subagentPolicy) formData.subagent_policy = subagentPolicy;

            const providers = [];
            const providerFields = document.querySelectorAll('#opencode_providers_container .subagent-provider-json');
            for (const field of providerFields) {{
                const raw = field.value.trim();
                if (!raw) continue;
                providers.push(parseProviderEntry(raw));
            }}
            if (providers.length) formData.subagent_providers = providers;
        }}
        if (githubRepository) {{
            formData.github_dataset = {{
                repository_url: githubRepositoryUrl,
                ref: githubRef,
                subdirectory: githubSubdirectory,
            }};
        }}

        // Advanced fields
        const datasetPattern = document.getElementById('dataset_pattern').value.trim();
        if (datasetPattern) formData.dataset_pattern = datasetPattern;

        const nTasks = document.getElementById('n_tasks').value.trim();
        if (nTasks) formData.n_tasks = parseInt(nTasks);

        const modelMaxLen = document.getElementById('model_max_len').value.trim();
        if (modelMaxLen) formData.model_max_len = parseInt(modelMaxLen);

        const beforeScript = document.getElementById('before_script').value.trim();
        if (beforeScript) formData.before_script = beforeScript;

        const agentVersion = document.getElementById('agent_version').value.trim();
        if (agentVersion) formData.agent_version = agentVersion;

        const extraHarborFlags = parseKeyValueLines('extra_harbor_flags');
        if (extraHarborFlags.length) formData.extra_harbor_flags = extraHarborFlags;

        const retryInclude = parseListField('retry_include');
        if (retryInclude.length) formData.retry_include = retryInclude;

        const maxRetries = document.getElementById('max_retries').value.trim();
        if (maxRetries !== '') formData.max_retries = Number(maxRetries);

        const response = await fetch('/jobs', {{
            method: 'POST',
            headers,
            body: JSON.stringify(formData),
        }});

        const data = await response.json();

        if (!response.ok) {{
            throw new Error(data.detail || `HTTP ${{response.status}}`);
        }}

        status.textContent = `Job created: ${{data.job_id}}`;
        status.style.color = 'green';
        document.getElementById('job-form').reset();

        // Refresh job list after a short delay
        setTimeout(() => location.reload(), 1500);
    }} catch (err) {{
        status.textContent = `Error: ${{err.message}}`;
        status.style.color = 'red';
        btn.disabled = false;
        btn.textContent = 'Submit Job';
    }} finally {{
        githubTokenInput.value = '';
        modelApiKeyInput.value = '';
        delete headers['X-GitHub-Token'];
        delete headers['X-Model-API-Key'];
    }}
}}

function checkApiKey() {{
    const apiKey = localStorage.getItem('coding_agent_bench_api_key');
    const status = document.getElementById('submit-status');
    if (!apiKey) {{
        status.textContent = '⚠ API key not set. Set it in the header above first.';
        status.style.color = '#cc6600';
    }}
}}

let concurrencyLookupId = 0;
let concurrencyLookupPromise = Promise.resolve();
let lookedUpConcurrency = null;

async function updateMaxConcurrency() {{
    const modelName = document.getElementById('model_name').value;
    const serverUrl = document.getElementById('server_url').value.trim();
    const concurrencyInput = document.getElementById('n_concurrent');
    const warning = document.getElementById('n-concurrent-warning');
    const lookupId = ++concurrencyLookupId;

    warning.textContent = '';
    if (concurrencyInput.value === lookedUpConcurrency) concurrencyInput.value = '';
    lookedUpConcurrency = null;

    if (!modelName || !serverUrl.toLowerCase().startsWith(NEBIUS_PREFIX)) return;

    const gpuConfig = serverUrl.substring(NEBIUS_PREFIX.length).toLowerCase();
    if (!gpuConfig) return;

    try {{
        const params = new URLSearchParams({{ model_name: modelName, gpu_config: gpuConfig }});
        const response = await fetch(`/api/model-max-concurrency?${{params}}`);

        if (lookupId !== concurrencyLookupId) return;

        if (response.status === 404) {{
            warning.textContent = 'No validated concurrency is available for this model and hardware. You can still submit the job.';
            return;
        }}
        if (!response.ok) throw new Error(`HTTP ${{response.status}}`);

        const data = await response.json();
        if (Number.isInteger(data.max_concurrency) && data.max_concurrency > 0) {{
            concurrencyInput.value = data.max_concurrency;
            lookedUpConcurrency = String(data.max_concurrency);
        }}
    }} catch (error) {{
        if (lookupId === concurrencyLookupId) console.warn('Could not fetch max concurrency:', error);
    }}
}}

function startMaxConcurrencyLookup() {{
    concurrencyLookupPromise = updateMaxConcurrency();
}}

document.getElementById('model_name').addEventListener('change', startMaxConcurrencyLookup);
document.getElementById('server_url').addEventListener('change', startMaxConcurrencyLookup);
document.getElementById('model_name').addEventListener('change', updateJobName);
document.getElementById('agent').addEventListener('change', updateJobName);
document.getElementById('dataset').addEventListener('input', updateJobName);
document.getElementById('github_repo').addEventListener('input', updateJobName);
document.getElementById('job_name').addEventListener('input', () => {{
    jobNameManuallyEdited = true;
    updateJobNameWarning();
}});

updateJobName();
checkApiKey();
syncSubagentRemoveButtons();
syncProviderRemoveButtons();
</script>
"""


def _build_basic_fields_html(
    models: list[str],
    agents: list[str],
    nebius_configs: list[str],
    nebius_enabled: bool,
) -> str:
    """Build HTML for the basic (always visible) form fields."""
    model_options = "".join(
        f'<option value="{html.escape(m)}">{html.escape(m)}</option>' for m in models
    )
    agent_options = "".join(
        f'<option value="{html.escape(a)}">{html.escape(a)}</option>' for a in agents
    )
    nebius_config_options = "".join(
        f'<option value="{html.escape(NEBIUS_PREFIX + config)}">'
        for config in nebius_configs
    )

    nebius_help = ""
    if nebius_enabled:
        nebius_help = '<br><small style="color: #666;">Or use nebius-&lt;config&gt; (e.g., nebius-h200)</small>'
    else:
        nebius_help = '<br><small style="color: #999;">Nebius instances not enabled</small>'

    return f"""
        <div>
            <label for="job_name" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Job Name</label>
            <input type="text" id="job_name" name="job_name"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                   placeholder="Generated from model, benchmark, and agent">
            <small id="job-name-warning" style="display: block; color: #cc6600; margin-top: 0.25rem;"></small>
        </div>
        <div>
            <label for="agent" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Agent *</label>
            <select id="agent" name="agent" required
                    style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;">
                {agent_options}
            </select>
        </div>
        <div>
            <label for="dataset" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Harbor Dataset (optional when using GitHub)</label>
            <input type="text" id="dataset" name="dataset"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                   placeholder="Harbor dataset name (or leave blank when using GitHub)">
        </div>
        <div>
            <label for="model_name" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Model *</label>
            <input type="text" id="model_name" name="model_name" required
                    list="model-options"
                    style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;">
            <datalist id="model-options">{model_options}</datalist>
        </div>
        <div>
            <label for="server_url" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Server URL *</label>
            <input type="text" id="server_url" name="server_url" required
                   list="nebius-config-options"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                   placeholder="http://localhost:8000">
            <datalist id="nebius-config-options">{nebius_config_options}</datalist>
            {nebius_help}
        </div>
        <div>
            <label for="model_api_key" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Model API Key (optional)</label>
            <input type="password" id="model_api_key" name="model_api_key" autocomplete="new-password" autocapitalize="off" spellcheck="false"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                   placeholder="Required for authenticated model endpoints">
            <small style="color: #666;">Sent only in the request header and cleared after submission.</small>
        </div>
        <div>
            <label for="n_concurrent" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Concurrent Tasks</label>
            <input type="number" id="n_concurrent" name="n_concurrent" value="1" min="1"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;">
            <small id="n-concurrent-warning" style="display: block; color: #cc6600; margin-top: 0.25rem;"></small>
        </div>
"""


def _build_advanced_fields_html(
    nebius_configs: list[str], nebius_enabled: bool
) -> str:
    """Build HTML for the optional/advanced form fields."""
    return """
        <div>
            <label for="dataset_pattern" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Dataset Pattern</label>
            <input type="text" id="dataset_pattern" name="dataset_pattern"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                   placeholder="e.g., *hard*">
        </div>
        <div>
            <label for="n_tasks" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Total Tasks</label>
            <input type="number" id="n_tasks" name="n_tasks" min="1"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                   placeholder="Leave empty for all">
        </div>
        <div>
            <label for="model_max_len" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Max Context Length</label>
            <input type="number" id="model_max_len" name="model_max_len" min="1"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                   placeholder="Leave empty for default">
        </div>
        <div>
            <label for="agent_version" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Agent Version</label>
            <input type="text" id="agent_version" name="agent_version"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                   placeholder="Leave empty for default">
        </div>
        <div style="grid-column: 1 / -1;">
            <label for="skills" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Skills</label>
            <textarea id="skills" name="skills" rows="2"
                      style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: monospace;"
                      placeholder="Comma-separated Git sources, e.g. org/repo@main"></textarea>
            <small style="color: #666;">Provide Git sources separated by commas.</small>
        </div>
        <div style="grid-column: 1 / -1;">
            <label style="display: block; font-weight: bold; margin-bottom: 0.25rem;">OpenCode Subagents (Markdown)</label>
            <div id="opencode_subagents_container">
                <div class="subagent-entry" style="margin-bottom: 0.5rem;">
                    <textarea id="opencode_subagent" name="opencode_subagent" class="subagent-markdown" rows="6"
                              style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: monospace;"
                              placeholder="OpenCode-only. YAML frontmatter with name, description, and mode: subagent. Any role is allowed (architect, implementer, tester, reviewer, ...)."></textarea>
                    <button type="button" class="subagent-remove" onclick="removeSubagentEntry(this)" style="margin-top: 0.25rem;">Remove subagent</button>
                </div>
            </div>
            <button type="button" onclick="addSubagentEntry()" style="margin-top: 0.25rem;">+ Add subagent</button>
            <small style="color: #666; display: block;">Add one entry per subagent. Subagents are role-agnostic; reviewers are just one example.</small>
        </div>
        <div style="grid-column: 1 / -1;">
            <label for="opencode_subagent_policy" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">OpenCode Escalation Policy (Markdown)</label>
            <textarea id="opencode_subagent_policy" name="opencode_subagent_policy" rows="4"
                      style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: monospace;"
                      placeholder="Optional guidance appended to each task instruction. Requires a subagent."></textarea>
        </div>
        <div style="grid-column: 1 / -1;">
            <label style="display: block; font-weight: bold; margin-bottom: 0.25rem;">OpenCode Subagent Providers (JSON)</label>
            <div id="opencode_providers_container">
                <div class="provider-entry" style="margin-bottom: 0.5rem;">
                    <textarea id="opencode_subagent_provider" name="opencode_subagent_provider" class="subagent-provider-json" rows="6"
                              style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: monospace;"
                              placeholder='OpenCode provider mapping, e.g. {"my-provider":{"npm":"@ai-sdk/openai-compatible","options":{"baseURL":"https://...","apiKey":"{env:MY_PROVIDER_API_KEY}"},"models":{"my-model":{}}}}'></textarea>
                    <button type="button" class="provider-remove" onclick="removeProviderEntry(this)" style="margin-top: 0.25rem;">Remove provider</button>
                </div>
            </div>
            <button type="button" onclick="addProviderEntry()" style="margin-top: 0.25rem;">+ Add provider</button>
            <small style="color: #666;">One JSON object per provider. Credentials must use OpenCode environment-variable interpolation, never a raw API key. Each subagent model "provider/model" must reference a configured provider or the primary model.</small>
        </div>
        <div style="grid-column: 1 / -1;">
            <label for="before_script" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Before Script</label>
            <textarea id="before_script" name="before_script" rows="3"
                      style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: monospace;"
                      placeholder="Commands to run before execution..."></textarea>
        </div>
        <div>
            <label for="max_retries" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Max Retries</label>
            <input type="number" id="max_retries" name="max_retries" min="0"
                   style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                   placeholder="Leave empty for default (1)">
        </div>
        <div>
            <label for="retry_include" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Retry Error Types</label>
            <textarea id="retry_include" name="retry_include" rows="2"
                      style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: monospace;"
                      placeholder="One per line or comma-separated, e.g. AgentTimeoutError"></textarea>
            <small style="color: #666;">Error types to retry (Harbor's --retry-include). Leave empty for defaults.</small>
        </div>
        <div style="grid-column: 1 / -1;">
            <label for="extra_harbor_flags" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Extra Harbor Flags</label>
            <textarea id="extra_harbor_flags" name="extra_harbor_flags" rows="5"
                      style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box; font-family: monospace;"
                      placeholder="One Harbor argument or shell-style fragment per line, e.g.&#10;--agent-timeout-multiplier=2&#10;--ae 'CLAUDE_CODE_USE_VERTEX=1'&#10;--some-future-harbor-flag"></textarea>
            <small style="color: #666;">Appended to the final Harbor command. Use --flag=value when possible; CAB-owned or blocked flags are rejected.</small>
        </div>
        <div id="github-dataset-fields" style="grid-column: 1 / -1; display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; padding: 1rem; border: 1px solid #ddd; border-radius: 6px; background: #f7f9fc; box-sizing: border-box;">
            <div style="grid-column: 1 / -1;">
                <label for="github_repo" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">GitHub Repository Dataset (optional)</label>
                <input type="text" id="github_repo" autocomplete="off"
                       style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                       placeholder="owner/repository or https://github.com/owner/repository">
                <small style="display: block; color: #666; margin-top: 0.25rem;">The job pod downloads this repository and runs Harbor on the selected directory. Public repositories need no GitHub token. An optional token is held only in queue memory, passed to the pod through stdin, and discarded after preparation.</small>
            </div>
            <div>
                <label for="github_ref" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">GitHub Branch, Tag, or Commit</label>
                <input type="text" id="github_ref" autocomplete="off"
                       style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                       placeholder="Default branch">
            </div>
            <div>
                <label for="github_subdirectory" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">Dataset Directory in Repository</label>
                <input type="text" id="github_subdirectory" autocomplete="off"
                       style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                       value="tasks" placeholder="e.g., benchmarks/my-dataset">
                <small style="display: block; color: #666; margin-top: 0.25rem;">Defaults to tasks/. Set a path relative to the repository root; clear the field to use the repository root.</small>
            </div>
            <div style="grid-column: 1 / -1;">
                <label for="github_token" style="display: block; font-weight: bold; margin-bottom: 0.25rem;">GitHub Token (private repos only)</label>
                <input type="password" id="github_token" autocomplete="new-password" autocapitalize="off" spellcheck="false"
                       style="width: 100%; padding: 0.5rem; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;"
                       placeholder="Read-only access to this repository">
            </div>
        </div>
    """


def _build_model_gpu_validation_table_html() -> str:
    """Build a table showing validated model/GPU concurrency combinations."""
    gpu_configs = list(RESOURCE_CONFIGS)
    header_cells = "".join(
        f'<th scope="col">{html.escape(config.name)}</th>' for config in gpu_configs
    )

    rows = []
    for model_name, model_config in MODEL_REGISTRY.items():
        cells = []
        for gpu_config in gpu_configs:
            concurrency = gpu_config.model_concurrency.get(model_config.name)
            value = str(concurrency) if concurrency is not None else "&mdash;"
            cells.append(f'<td style="text-align: center;">{value}</td>')
        rows.append(
            f'<tr><th scope="row">{html.escape(model_name)}</th>{"".join(cells)}</tr>'
        )

    if not rows:
        return ""

    return f"""
        <div style="margin-top: 1.5rem;">
            <h3 style="margin-bottom: 0.25rem;">Validated Model/GPU Configurations</h3>
            <small style="color: #666;">Maximum validated concurrent tasks. A dash means this model/GPU combination has not been validated.</small>
            <div style="overflow-x: auto; margin-top: 0.5rem;">
                <table style="min-width: max-content; margin-bottom: 0;">
                    <thead><tr><th scope="col">Model</th>{header_cells}</tr></thead>
                    <tbody>{"".join(rows)}</tbody>
                </table>
            </div>
        </div>
    """
