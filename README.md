# Light Show

Design a light show for two RGBW moving heads. Analyze a local audio file, turn a model’s lighting plan into timed DMX cues and inspect the result in a 3D simulator.

![Two simulated moving heads crossing cyan and magenta beams with live DMX channel values](docs/preview.png)

Screenshot from **Preview lights** in the 3D simulator. The two fixtures and their DMX values are simulated.

## Preview the lights

Start with Python 3.12 on macOS. Run these commands from the repository root.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python FINAL_LIGHT_JOB_SIM/server.py
```

Open [the simulator](http://127.0.0.1:8003) and choose **Preview lights**. The silent sample runs in the browser without hardware, a song or API credentials. Drag to orbit, scroll to zoom and select **Stop** to clear the scene.

## Design a show

Copy [the settings template](.env.example) with `cp .env.example .env` on first setup. Choose one provider and enter your own credential in the local file.

| LLM_PROVIDER | Required key | Model and endpoint |
| --- | --- | --- |
| `openai` | `OPENAI_API_KEY` | `OPENAI_MODEL` |
| `gemini` | `GEMINI_API_KEY` | `GEMINI_MODEL` |
| `lm_studio` | `LM_STUDIO_API_KEY` | Enable server authentication and set `LM_STUDIO_MODEL` and `LM_STUDIO_URL` |
| `compatible` | `COMPATIBLE_API_KEY` | Set `COMPATIBLE_BASE_URL` and `COMPATIBLE_MODEL` for a Chat Completions endpoint |

Choose a model available to your account that supports JSON output. Use HTTPS for remote endpoints. The app analyzes audio locally and sends a numeric summary and your lighting directions to the selected provider. Provider usage may incur charges.

Place a local audio file you have permission to use in the project root. For a file called `track.wav`, run

```sh
.venv/bin/python Lumos_Music.py track.wav
```

In the simulator, choose **Play** and select `show_keyframes.json`. The shared player reads the audio filename from the show file. Keep media, generated shows, prompts and credentials private.

## Control panel and fixtures

Run `.venv/bin/python web_ui/server.py` and open [the control panel](http://127.0.0.1:8010). Use an existing show or configure a separate `YOUTUBE_API` for search. Some media formats require FFmpeg. Restart the server after changing settings.

**Real playback moves fixtures.** Check the [13-channel fixture profile](config/fixtures/mfl_13ch.json) and [two-light patch](config/patch.json) against your equipment before connecting an OpenDMX interface. Confirm audio routing and calibrate wireless output. The control panel requires explicit arming for real playback and calibration. Strobe is disabled by default.

The [simulator](FINAL_LIGHT_JOB_SIM) includes [Three.js and OrbitControls](FINAL_LIGHT_JOB_SIM/static/vendor/THREE-LICENSE.txt) under their original MIT notice.

## Contributing

See the [contribution guide](CONTRIBUTING.md) for a small first change and the checks to run.

Created by [Tron3398-AI](https://github.com/Tron3398-AI) · [MIT license](LICENSE)
