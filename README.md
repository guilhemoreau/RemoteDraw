![RemoteDraw](docs/images/cover.png)

# RemoteDraw

A small web interface for the [AxiDraw](https://axidraw.com) pen plotter, served by a Raspberry Pi. Plug the plotter into the Pi, open its address (`http://axidraw.local` by default) from any computer on the network, drop an SVG, press Plot.

![The Plot tab](docs/images/screenshot.png)

- True-to-scale preview on an A3 sheet, with rotation
- Time estimate, pause, resume and cancel
- Pen, speed and path-order settings, kept between sessions
- **Cut (beta):** drag-knife paths for paper and card, with blade offset and overlap
- Plain Python, no dependency other than the AxiDraw software. Runs on a first-generation Pi.

## Install

You need an AxiDraw, a Raspberry Pi on your network, and a computer with `ssh` and `rsync`.

**1. Name your plotter.** The name becomes its address: `axidraw` gives `http://axidraw.local`. Keep that one if you have a single AxiDraw, or pick your own, such as `plotter-1`. Use letters, digits and hyphens. Every plotter on the network needs a different name.

**2. Prepare the Pi.** Write Raspberry Pi OS Lite to an SD card with [Raspberry Pi Imager](https://www.raspberrypi.com/software/). In its settings, set the hostname to the name you chose, the user to `pi`, and turn on SSH with your public key. The user must be able to run `sudo` without a password.

**3. Install the AxiDraw software on the Pi.** Replace `axidraw` with your name.

```sh
ssh pi@axidraw.local
sudo apt update && sudo apt install -y python3-venv python3-lxml rsync
python3 -m venv --system-site-packages ~/axidraw-venv
~/axidraw-venv/bin/pip install https://cdn.evilmadscientist.com/dl/ad/public/AxiDraw_API.zip
exit
```

**4. Deploy RemoteDraw from your computer.** The script asks for the name.

```sh
git clone https://github.com/guilhemoreau/RemoteDraw.git
cd RemoteDraw
./deploy/deploy.sh
```

Open `http://<name>.local`. The server starts by itself whenever the Pi is powered on. Run `deploy.sh` again to update it.

In **Advanced**, set **Model** to match your AxiDraw before the first plot: it sets the travel limits.

### Several plotters

Use one Pi per AxiDraw and repeat steps 1 to 3 for each, with its own name. Then install or update them all at once:

```sh
./deploy/deploy.sh plotter-1 plotter-2 plotter-3
```

Each plotter has its own page, and its name shows in the browser tab. Updating pauses a running plot; resume it from the page.

> There is no login. Anyone on the network can use the plotter, so do not expose the Pi to the internet.

## Use

**Plot**

1. With the motors off, push the carriage to the home corner (top left, the dot in the preview).
2. Drop an SVG on the page. The preview shows where it lands on the sheet.
3. Fit the pen: **Down**, adjust, **Up**.
4. Press **Plot**. Pause and resume at any time. Cancel brings the carriage home.

**Cut (beta)** works the same way with a drag knife. Choose shapes, holes or both, then set the passes and knife depth. Solid lines show the cut, dotted lines the path of the knife holder. Test on a scrap first.

**Advanced** holds pen heights and delays, path order, blade settings and the machine model, plus restart and shutdown. Shut the Pi down there before unplugging it.

The pill at the top right shows the current state, or *Not connected* when the AxiDraw's USB cable is unplugged.

Sample files are in [`demo/`](demo). If something goes wrong, every command sent to the plotter is logged on the Pi in `~/axidraw-data/commands.log`.

## Later, maybe

- **Several AxiDraws on one server.** For now each plotter needs its own Raspberry Pi, see [Several plotters](#several-plotters).

## Develop

Run it locally without a plotter, using the simulated one from the tests:

```sh
python3 -m axidraw_web --port 8000 --data /tmp/axidraw-data --axicli "python3 $PWD/tests/fake_axicli.py"
python3 -m unittest discover -s tests
```

| | |
|---|---|
| `axidraw_web/` | server, job control, knife paths, web page |
| `deploy/` | deploy script and systemd service |
| `demo/` | A3 test files |
| `docs/` | design notes |

## License

Open source under the [MIT License](LICENSE). Built with [Claude Code](https://claude.com/claude-code).

RemoteDraw is an independent project, not affiliated with Evil Mad Scientist or Bantam Tools.
