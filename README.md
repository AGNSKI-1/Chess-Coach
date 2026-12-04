# Chess Coach

A local Streamlit app for reviewing completed Chess.com games. Load a username, inspect recent results, and choose a game. Use Previous, Next, or the move dropdown to replay both sides. Select Explain this move for an AI lesson on the current position.

## Run locally

On Windows x86-64, install Python 3.11 or newer. The project includes the Windows x86-64 Stockfish executable. Run these commands from the project directory in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:STOCKFISH_PATH = "$PWD\stockfish-windows-x86-64-universal\stockfish\stockfish-windows-x86-64-universal.exe"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Review games and use Stockfish immediately. To generate coaching explanations, choose one provider in the sidebar.

- **OpenAI.** For API key setup, set `$env:OPENAI_API_KEY = '<your API key>'` in PowerShell before launching Streamlit, then select **OpenAI** in the sidebar. This option works without Ollama. The default model is `gpt-4o-mini`. If you change it, choose a model that supports [Structured Outputs](https://platform.openai.com/docs/guides/structured-outputs). Requesting an explanation sends game evidence to OpenAI and may incur API charges.
- **Ollama.** Install and open [Ollama](https://ollama.com/download), then run `ollama pull qwen3:4b` once. For another local model, pull its tag and enter that tag in the sidebar. Choose a chat model that supports [structured outputs](https://docs.ollama.com/capabilities/structured-outputs). If you installed the CLI alone, start `ollama serve` in a separate terminal. The default Qwen download is about 2.5 GB and runs locally without paid API tokens.

On macOS, Linux, or Windows ARM64, install a [Stockfish build for your platform](https://stockfishchess.org/download/) and set `STOCKFISH_PATH` to that executable. You can omit the variable if `stockfish` is on PATH. On macOS or Linux, use `.venv/bin/python` and set environment variables with `export`.

## How the review works

- **History.** Reads the [Chess.com monthly archives](https://www.chess.com/news/view/published-data-api) newest first until it has up to 100 completed standard games. The sample includes rated and unrated games. Results, color splits and time-control splits describe the same sample. The displayed rating per time control comes from the most recent rated game in that sample.
- **Engine.** Replays each ply of the selected PGN with python-chess. Stockfish compares its preferred move with a search restricted to the move played when they differ. Each search uses a 25,000-node budget. Scores are from the mover's perspective. The review marks up to three player moves with the largest expected-score drops of at least 12 percentage points, using the Stockfish 16 WDL model.
- **Coach.** When requested, the selected provider explains the current move and offers a practice question or exercise. It receives the starting position, engine lines and scores, verified captures and checks, sample statistics, and up to three earlier critical mistakes from the current game or older games reviewed in this session. The app sends this evidence only to the selected provider when you request an explanation.

## Limitations

The public archive may lag behind recent play. Analyzing both sides takes longer in long games. Stockfish's bounded search can miss deeper tactics, and short continuations sometimes leave positional differences unclear. The prompt asks the coach to acknowledge uncertainty and avoid adding moves or statistics. The explanation is generated prose and may still misinterpret a position. Verified moves and scores are displayed directly from the engine. Cross-game mistake context comes from games you explicitly analyze in the current session. Result statistics alone cannot establish recurring tactical weaknesses.

## Verification

Run the regression suite from the project directory in the same PowerShell window where you set `STOCKFISH_PATH`.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The tests use local fixtures for Chess.com, Ollama, and OpenAI, so they run offline after installing the Python dependencies. Set `STOCKFISH_PATH` or put Stockfish on PATH to include the real-engine test. On macOS or Linux, substitute `.venv/bin/python`.

All 13 regression tests passed on Windows with the bundled Stockfish. The engine smoke test analyzes all four plies of a Fool's Mate fixture under Streamlit's Windows event-loop policy. Streamlit AppTest covers navigation, earlier mistake context, and lesson caching by provider and model. The OpenAI integration is tested with mocked responses.

Streamlit AppTest also verified that the installed Qwen3:4b model generated and rendered a lesson using real Stockfish evidence through the local Ollama service. The Windows test used the CPU retry after the GPU reported a CUDA error.

## Performance

On the development Windows machine, Stockfish 19 analyzed a 60-ply test game in about 7 seconds. Warm Qwen3 requests took about 6–7 seconds on the CPU for short lessons. Ten cached move-navigation reruns took a median of 37 ms in Streamlit AppTest, which measures server-side execution without browser rendering. These are local measurements and vary with the game, output length, and hardware.

After a CUDA failure, the app remembers to use the CPU until Streamlit restarts. This avoids retrying the same failing GPU path on each new lesson. The Stockfish search budget and coaching context are unchanged. Navigating a reviewed game and revisiting an existing lesson reuse results stored for the current session.

## Bundled Stockfish

The Chess Coach application is available under the MIT license. The bundled Stockfish distribution includes its [source directory](stockfish-windows-x86-64-universal/stockfish/src) and [GPL license](stockfish-windows-x86-64-universal/stockfish/Copying.txt).
