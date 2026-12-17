<p align="center">
  <a>English</a> | <a href="./README.zh.md">中文</a> | <a href="./FAQ.md">FAQ</a> | <a href="https://mp.weixin.qq.com/s?__biz=MzkxMzYyNDM2NA==&mid=2247484506&idx=1&sn=b7eb6de68f84bed03001375d08e08ce9&chksm=c17b9819f60c110fd14e652c104237821b95a13da04618e98d2cf27afa798cb45e53cf50f5bd&token=1402046775&lang=zh_CN&poc_token=HKmRi2WjP7gf9CVwvLWQ2cRhrUR3wmbB9-fNZdD4" target="__blank">使用文档</a>
</p>

<p align="center">
<a href="#">
<img src="./perfcattle/static/logo/logo.svg" alt="PerfCattle 性能牛" width="120">
</a>
<br>
<b>PerfCattle · 性能牛</b>
</p>
<p align="center">
<a href="https://pypi.org/project/perfcattle/" target="__blank"><img src="https://img.shields.io/pypi/v/perfcattle" alt="perfcattle preview"></a>
<a href="https://pepy.tech/project/perfcattle" target="__blank"><img src="https://static.pepy.tech/personalized-badge/perfcattle?period=total&units=international_system&left_color=grey&right_color=orange&left_text=downloads"></a>

<br>
</p>

## 🔎Preview

PerfCattle (性能牛) - Real-time collection tool for Android/iOS performance data.

Quickly locate and analyze performance issues to improve application performance and quality. No need for ROOT/jailbreak, plug and play.

![PerfCattle](perfcattle/static/image/readme/home.png)

## 📦Requirements

- Install Python 3.10 + [**Download**](https://www.python.org/downloads/)
- Install adb and configure environment variables (PerfCattle's  adb may not necessarily fit your computer) [**Download**](https://developer.android.com/studio/releases/platform-tools)

💡 If Windows users need to test ios, install and start Itunes. [**Documentation**](https://github.com/alibaba/taobao-iphone-device)  (Not support iOS17)

## 📥Installation

### default

```shell
pip install -U perfcattle    (pip install perfcattle==version)
```

### mirrors

```shell
pip install -i  https://mirrors.ustc.edu.cn/pypi/web/simple -U perfcattle
```

💡 If your network is unable to download through [pip install -U perfcattle], please try using mirrors to download, but the download of PerfCattle may not be the latest version.

### optional AI analysis

The local rules work without extra dependencies. To enable the optional DeepSeek report, install the `agent` extra (or install `langchain-core` / `langchain-openai` yourself):

```shell
pip install -U "perfcattle[agent]"
```

After restarting, configure the Base URL, API Key and model from **AI Settings** on the analysis page. Reasoning models such as `deepseek-v4-pro` can be slow; if the configured server offers `deepseek-flash`, use it for faster analysis.

## 🚀Quickstart

### default

```shell
python -m perfcattle
```

### customize

```shell
python -m perfcattle --host=ip --port=port
```

### Log file

PerfCattle writes runtime logs to `logs/perfcattle.log` in the current directory by default. The console only shows errors.

```shell
python -m perfcattle --log_file=/path/to/perfcattle.log
```

## 🏴󠁣󠁩󠁣󠁭󠁿Python API

```python
# perfcattle version : >= 2.8.5
from perfcattle.service.monitor import AppPerformanceMonitor
from perfcattle.device.manager import Devices

d = Devices()
processList = d.getPid(deviceId='ca6bd5a5', pkgName='com.bilibili.app.in') # for android
print(processList) # ['{pid}:{packagename}',...]

apm = AppPerformanceMonitor(pkgName='com.bilibili.app.in',platform='Android', deviceId='ca6bd5a5', surfaceview=True, 
                            noLog=False, pid=None, record=False, collect_all=False, duration=0)
# apm = AppPerformanceMonitor(pkgName='com.bilibili.app.in', platform='iOS') only supports one device
# surfaceview： False = gfxinfo (Developer - GPU rendering mode - adb shell dumpsys gfxinfo)
# noLog : False (Save test data to log file)

# ************* Collect a performance parameter ************* #
cpu = apm.collectCpu() # %
memory = apm.collectMemory() # MB
memory_detail = apm.collectMemoryDetail() # MB
network = apm.collectNetwork(wifi=True) # KB
fps = apm.collectFps() # HZ
battery = apm.collectBattery() # level:% temperature:°C current:mA voltage:mV power:w
gpu = apm.collectGpu() # %
disk = apm.collectDisk()
thermal = apm.collectThermal()
# ************* Collect all performance parameter ************* #
 
if __name__ == '__main__':
  apm = AppPerformanceMonitor(pkgName='com.bilibili.app.in',platform='Android', deviceId='ca6bd5a5', surfaceview=True, 
                              noLog=False, pid=None, record=False, collect_all=True, duration=0)
  # apm = AppPerformanceMonitor(pkgName='com.bilibili.app.in', platform='iOS',  deviceId='xxxx', noLog=False, record=False, collect_all=True, duration=0)
  #duration: running time (second)
  #record: record android screen
  apm.collectAll(report_path=None) # report_path='/test/report.html'

# in other python file
from perfcattle.service.monitor import AppPerformanceMonitor

AppPerformanceMonitor.stop() # stop perfcattle
```

## 🏴󠁣󠁩󠁣󠁭󠁿Service API

### Start the service in the background

```
# perfcattle version >= 2.1.5

macOS/Linux: nohup python3 -m perfcattle &
Windows: start /min python3 -m perfcattle &
```

### Request performance data from api

```shell
Android: http://{ip}:{port}/apm/collect?platform=Android&deviceid=ca6bd5a5&pkgname=com.bilibili.app.in&target=cpu
iOS: http://{ip}:{port}/apm/collect?platform=iOS&pkgname=com.bilibili.app.in&target=cpu

target in ['cpu','memory','memory_detail','network','fps','battery','gpu']
```

## 🔥Features

* **No ROOT/Jailbreak:** No need of Root for Android devices, Jailbreak for iOS devices. Efficiently solving the test and analysis challenges in Android & iOS performance.
* **Data Integrality:** We provide the data about CPU, GPU, Memory, Battery, Network,FPS, Jank, etc., which you may easy to get.
* **Beautiful Report:** A beautiful and detailed report analysis, where to store, visualize, edit, manage, and download all the test cases collected with PerfCattle no matter where you are or when is it.
* **Useful Monitoring Settings:** Support setting alarm values, collecting duration, and accessing mobile devices on other PC machines during the monitoring process.
* **PK Model:** Supports simultaneous comparative testing of two mobile devices.

  - 🌱2-devices: test the same app on two different phones.
  - 🌱2-apps: test two different apps on two phones with the same configuration.
* **Multi-Report Compare:** Select 2–6 normal reports of the same app and platform on the report page. The summary table expands per scene, and multi-metric charts are split into separate charts with one series per scene.
* **Collect In Python/API:** Support Python and API to collect performance data, helping users easily integrate into automated testing processes.
* **GPU Extended Stats:** Optional GPU clock, bus vote, temperature, memory and Adreno read/write bandwidth. On newer Adreno GPUs (a7xx/a8xx) the helper also collects Snapdragon Profiler-style counters: GPU utilization, bus busy, SP/texture/vertex memory read bandwidth, average bytes per fragment/vertex, cache hit/miss, linear/nearest-filtering percentages, fragment/vertex shading time percentages, shader ALU/wave occupancy, load-store utilization, stall percentages, and primitive-processing counters (Pre-clipped Polygons, % Prims Clipped / Trivially Rejected, Average Polygon Area, Average Vertices / Polygon, Reused Vertices, Visible Primitive Bins). It also reports the geometry funnel — **Submitted Triangles/s** (TSE input prims), **Rasterized Triangles/s** (prims surviving LRZ) and **LRZ culling** (`LRZ Prims Killed/s`, `% LRZ Pixel Killed`) — on a dedicated "GPU Triangles & LRZ Culling" chart, in the segment table, and in the AI context. The counter-chart GPU utilization uses Snapdragon Profiler's max-clock normalization (`RBBM_STATUS_MASKED`); when `max_gpuclk` is hidden by the kernel it uses a known Adreno model boost clock, and only as a last resort the always-on GPU cycle counter. The main GPU Usage chart remains the KGSL busy-time percentage. Bandwidth is shown as **MB/frame** in the main GPU chart and as MB/s in the counter chart. The FPS summary also reports **1% Low** (average of the slowest 1% FPS samples; Unity's per-frame 1% Low remains in the Unity peaks line).
* **AI Analysis:** The analysis page can run deterministic local rules or an optional DeepSeek-compatible LLM report, with a configurable target FPS. The API key is saved only in the local user directory (`~/.perfcattle/agent.json`), never returned to the browser, and is not embedded in exported reports. LLM results are cached per scene; when a valid analysis already exists it is included in the exported HTML report automatically. Without an API key, missing LangChain dependencies, or a network error, the agent falls back to the local rules report.
* **Capture Tags & Segment Analysis:** During capture, click **Point Tag** to mark an instant, or **Start Tag** / **End Tag** to define a labelled interval. Tags are written to `tags.log` and move with the scene; an unclosed range extends to the end of the capture. The analysis page and exported HTML reports list the tags and aggregate FPS, GPU, CPU, temperature, shader and primitive metrics for each labelled range (or, for point-only captures, between every pair of consecutive tags), using human-friendly units such as M/s, GB/s and px. On the analysis page, tags appear as markers/ranges on the charts; drag on any chart to select a range, or choose start/end tags. The selected range shows its averages in a friendly summary, updates chart legend averages, and can be sent directly to the AI analysis card. The AI analysis card can analyze either the whole scene or one selected segment, with a separate cache entry and target-FPS setting.
* **Unity Capture:** Record Unity Profiler / MemoryProfiler data alongside the normal APM session. It tries a drop-in Unity helper first, then falls back to speaking the Editor's PlayerConnection protocol directly (Unity 2022.3 verified, no game changes). Raw files are archived under `report/<scene>/unity/`; exporting a test report bundles them with the performance data and an offline JSON.
* **Unity Profiler JSON Export:** Report export converts `profiler.raw` into JSON (frame/thread timings, hotspot markers, GC allocations, slowest-frame call trees) so captures can be analysed without Unity.
* **Comparison Export:** The compare page exports a ZIP with `compare.xls` / `compare.json` plus every report's original Excel, metadata, Unity Profiler JSON and `.raw` / `.snapshot` binaries.
* **Comparison HTML Export:** The compare page's "Export HTML" writes a self-contained `compare_<app>_<time>.html` with the summary tables and every chart's data embedded, so the comparison can be opened and read offline in a browser without running PerfCattle. Fields match the compare page and the export bundle.
* **Auditable Exports:** Report ZIPs also include every raw `.log`, `apm_session.json` and a `manifest.json` (per-file size and sample count), so the aggregate Excel/JSON can be re-checked offline. Collectors mark each sample with an explicit status (`ok` / `cached` / `missing` / `permission_denied` / ...) instead of faking failures as zeros, and a truncated Unity `profiler.raw` is flagged in `meta.json` (`raw_complete=false`).
* **Deep Profiler / Profiler Modules:** Tick the same Profiler Modules as the Unity Profiler and toggle Deep Profiler; in protocol mode both can be changed live during a capture (Deep Profiler requires the build's Deep Profiling Support).
* **Unity Game Panel:** Protocol mode parses the raw Profiler stream directly (Unity 2022.2+), with the in-game helper as an option. It shows CPU/GPU frame time, Draw Calls, SetPass Calls, Batches, Triangles, Vertices, GC Alloc, used memory, plus Render Textures, Used Buffers and vertex/index buffer uploads (count + memory), and writes them to the report and comparison pages on the same time axis as system CPU.
* **Unity Hotspots:** Per-frame Timeline (thread rows of marker blocks), Hierarchy (merged call paths with Total/Self/Calls/GC) and Raw Hierarchy (unmerged calls), with thread selection and sorting in the analysis page.
* **Unity Capture Guide:** [docs/UNITY_CAPTURE.md](docs/UNITY_CAPTURE.md) — supported PlayerConnection versions, wire format, Area→Category mapping, and the checklist for adding a new Unity version or Profiler feature.

## Develop

* https://github.com/pallets/flask
* https://github.com/tabler/tabler

## Browser

<img src="https://cdn.nlark.com/yuque/0/2023/png/153412/1677553244198-96ce5709-f33f-4038-888f-f330d1f74450.png" alt="Chrome" width="50px" height="50px" />

## Terminal

- windows: PowerShell
- macOS：iTerm2 (https://iterm2.com/)

## 💕Thanks

- https://github.com/alibaba/taobao-iphone-device
- https://github.com/Genymobile/scrcpy
