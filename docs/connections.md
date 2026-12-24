# Connect a language model

You don't need one. Every tool works without it. A connected model adds one thing today: a written explanation of an OutageLoom result, where each claim must cite real events from that result.

Two different secrets are easy to mix up:

| | Provider key | LanternKit access token |
|---|---|---|
| Who issues it | OpenAI, Anthropic or Google | LanternKit, on this computer |
| What it does | Lets you use a hosted model and bills your account | Lets a program on this computer use chosen tools through the [local API](local-api.md) |
| Costs money | Yes, when a model runs | No |
| Where it's kept | Your environment or your system's credential store | LanternKit stores only a hash, so it can't show the token again |

Never paste a provider key into a chat, an AI client, a command or a config file that you share.

## What the statuses mean

1. **Key found**: a key is set up here. Nobody has checked it.
2. **Key accepted**: the provider listed its models. No model has run, so billing may still fail.
3. **Inference verified**: a local model really answered made-up questions in the required form. The score shows how many it got right.

LanternKit doesn't send test questions to hosted models, because they could charge you.

## What leaves your computer

| Connection | What is sent |
|---|---|
| None | Nothing |
| Ollama or LM Studio | Nothing leaves. Requests go to 127.0.0.1 |
| `connections check` with a hosted provider | Your key, to that provider's own address |
| `explain` with a hosted provider | Up to 30 event lines from the result, plus the instructions. Run `lanternkit explain RUN --show` to read them first |

Event lines can hold names or addresses from your logs, so read them before you send them. VeilFrame has no route to a hosted model: images and recordings stay here.

LanternKit never switches provider or model by itself. If a local model fails, you get an error, not a hosted answer.

## Free: a model on your own computer

### Ollama

1. Install it from [ollama.com/download](https://ollama.com/download).
2. Turn off its cloud features, so a model can't run elsewhere. Put `{"disable_ollama_cloud": true}` in `~/.ollama/server.json`, or set `OLLAMA_NO_CLOUD=1`, then restart Ollama. Its [FAQ](https://docs.ollama.com/faq) covers each system. If the file already exists, add the setting to it.
3. Download a model with `ollama pull NAME`. Pick one from [the library](https://ollama.com/library) that fits your memory.
4. Connect and test it:

```sh
lanternkit connections check ollama
lanternkit connections use ollama NAME
lanternkit connections probe ollama NAME --confirm-local
```

### LM Studio

1. Install it from [lmstudio.ai](https://lmstudio.ai) and download a model in the app.
2. Start its [local server](https://lmstudio.ai/docs/developer) on port 1234. Leave sharing on your network off.
3. Use the same three commands with `lmstudio` in place of `ollama`, and leave out `--confirm-local`.

LanternKit sends no key to local servers, so an LM Studio server that asks for one won't work.

## Paid: a hosted model

You need your own account with the provider. Install the libraries with `pip install -e '.[cloud]'`.

### 1. Make a key

| Provider | Where | Keep it narrow |
|---|---|---|
| OpenAI | [platform.openai.com/api-keys](https://platform.openai.com/api-keys) | Choose Restricted, then allow only listing models and creating responses. [How permissions work](https://help.openai.com/en/articles/8867743-assign-api-key-permissions) |
| Anthropic | [platform.claude.com/settings/keys](https://platform.claude.com/settings/keys) | Make a separate workspace with a spend limit, and create the key in it. [Setup guide](https://platform.claude.com/docs/en/get-api-key) |
| Google Gemini | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | Restrict it to the Gemini API only. [About keys](https://ai.google.dev/gemini-api/docs/api-key) |

A ChatGPT or Claude chat subscription doesn't pay for API use.

### 2. Store it

The simplest way on every system is your system's credential store: Keychain on macOS, Credential Manager on Windows, or Secret Service or KWallet on Linux.

```sh
lanternkit connections key set openai      # or anthropic, gemini
```

It asks for the key and hides what you type. The AI connections screen can do the same.

To use an environment variable instead, set `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or `GEMINI_API_KEY`. These lines ask for the key, so it stays out of your command history, and last until you close the window:

```sh
# macOS (zsh)
read -s "OPENAI_API_KEY?Key: "; export OPENAI_API_KEY
# Linux (bash)
read -rsp "Key: " OPENAI_API_KEY; export OPENAI_API_KEY
```

```powershell
# Windows (PowerShell 7)
$env:OPENAI_API_KEY = Read-Host "Key" -MaskInput
```

To keep one on Windows, search Start for “environment variables” and add it for your account. An environment variable wins over a saved key.

### 3. Check it and choose a model

```sh
lanternkit connections check openai
lanternkit connections use openai MODEL
```

### 4. Allow spending

The limit is zero until you change it. Copy the two prices for your model from the provider's price page, because LanternKit doesn't guess them:

```sh
lanternkit connections limit --spend 0.05 --price-in PRICE --price-out PRICE
lanternkit explain RUN --show     # read what would be sent
lanternkit explain RUN
```

The limit applies to each run and is worked out from the prices you typed. Set a limit with the provider too.

### 5. Disconnect or replace a key

```sh
lanternkit connections forget              # forget the model
lanternkit connections key remove openai   # remove the saved key from this computer
```

Removing a key here doesn't cancel it. To cancel it, delete it on the provider's page above. To replace one, make the new key, run `key set` again, check it, then delete the old one. If a key has leaked, cancel it straight away.

## Fixes

| You see | Try |
|---|---|
| No key is set up | Run `key set`, or open a new terminal after setting the variable |
| HTTP 401 | The key is wrong or was cancelled. An old environment variable may be hiding a newer saved key |
| HTTP 403 | The key's permissions, or the project's or region's rules, don't allow this |
| HTTP 404, or a model that isn't listed | Run `connections check` and copy a name from the list |
| HTTP 429 | You've hit a rate limit or run out of credit. LanternKit doesn't retry. Check the provider's usage page |
| Took too long | A local model may be too big for your memory. Try a smaller one, or raise `connections limit --seconds` |
| Couldn't connect | Start Ollama or LM Studio. For a hosted provider, check your network |
| The answer had the wrong shape | The model can't follow the required format. Choose another |
| Working offline | Use Ollama, LM Studio or no model |

## What has been tested

Hosted providers are tested against stand-in replies only. No live provider has been called and nothing has been spent. The Ollama route was run against a real Ollama 0.40.25 server with an untrained model, which proves the connection but nothing about answer quality. LM Studio is tested against a stand-in server.
