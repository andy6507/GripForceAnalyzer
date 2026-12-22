# GripForceAnalyzer

Windows desktop application for collecting synchronized digital dynamometer and
Arduino FSR measurements. FSR output is treated as an uncalibrated sensor value;
the digital dynamometer is the reference instrument for future calibration.

## Current status

Webcam OCR, Arduino serial input, live plots and a single-trial comparison of
changes are available. Physical calibration and grip prediction remain future work.

## Arduino 및 악력 변화량 비교

### A0 단일 압력 센서와 D9 LED

1. 현재 스케치의 `Serial.begin(9600)`과 100ms마다 실행하는 `Serial.println(analogRead(A0))`를 그대로 사용합니다. D9의 점멸은 독립적으로 동작하며 동기화에 사용하지 않습니다.
2. Arduino IDE의 시리얼 모니터와 플로터를 닫습니다. **실시간 측정 → Arduino 압력 센서 → 새로고침**에서 Arduino Uno의 COM 포트를 고르고 **9600 → 연결**을 누릅니다. 연결 직후 보드가 재시작할 수 있으니 수신이 안정된 뒤 센서를 가볍게 눌러 A0 값이 변하는지 확인합니다.
3. 카메라를 연결하고 악력값이 보이면 **센서 비교 시작**을 누릅니다. 한 번 쥐고 LCD가 최대값 유지 상태로 바뀌기 전에 **비교 종료**를 누릅니다. 사진을 따로 수집하지 않는다면 **기록 시작**은 누르지 않아도 됩니다.
4. **변화량 분석**에서 같은 시각에 대응시킨 악력(kgf)과 A0 원시 출력(ADC 0~1023)을 위아래로 확인합니다. 각 그래프의 세로축은 독립적입니다. **변화량 산점도**는 연속된 센서 변화량과 악력 변화량을 비교합니다. 센서 수신 간격이 180ms를 넘으면 해당 변화량은 비우고, 악력 판독이 빠지면 해당 악력 차분도 비웁니다. 시작·종료 범위를 조정해 최대값 유지 구간을 제외할 수 있습니다.
5. **비교 기록 저장**으로 원본 `fsr.csv`와 `ocr.csv`, 비교 결과 `changes_adc.csv`를 저장합니다. 단일 센서의 원시값은 `adc1`, 비교 표의 ADC 차분은 `FSR1`입니다. 보정값과 저항은 추정하지 않습니다. 상관계수는 해당 구간에서 두 변화량의 선형 관계만 나타냅니다.

### 기존 2~3채널 스케치

1. Arduino IDE의 시리얼 모니터를 닫고 보드를 연결합니다. **Arduino / FSR sensors → Refresh**에서 CH340 포트를 선택하고 제공된 스케치에 맞춰 **9600 → Connect**를 누릅니다. 연결이 끊기면 포트를 다시 선택해 연결합니다.
2. A0, A1만 사용한다면 **Include A2**를 해제합니다. A2는 합계와 비교에서 빠지며 원본에는 보드가 전송한 모든 채널을 보존합니다. 예시 한 줄은 다음과 같습니다.

   `[1] 0.000 kgf (ADC=0)  |  [2] <0.050 kgf (ADC=18)  |  [3] -- kgf (ADC=1023)`

3. **Estimate**는 스케치의 미보정 출력입니다. `--`와 `<0.050`은 정확한 수치가 없으므로 해당 계산값과 합계를 비웁니다. ADC는 스케치가 전송한 10회 평균입니다. 저항은 제공된 10 kΩ 분압식으로 계산합니다. ADC 0의 저항은 빈칸입니다.
4. 카메라와 센서가 모두 동작할 때 **Start comparison**을 누르고 천천히 한 번 쥡니다. 손을 놓기 전 **Stop comparison**을 누르거나 **Changes**의 From/To로 최대값 유지 구간을 제외합니다. 시간은 첫 Arduino 수신 기준입니다. **Start capture**는 별도의 OCR 영상 수집 기능입니다.
5. **Changes**에서 ADC 또는 미보정 계산값과 채널을 선택합니다. 산점도 한 점은 연속된 두 Arduino 수신 사이의 센서 변화량과 같은 구간에 대응하는 악력계 변화량입니다. 합계의 변화량도 비교할 수 있습니다. 그래프 점선 보간값은 사용하지 않습니다.
6. **Save comparison**은 새 폴더에 전체 시리얼 수신값 `fsr.csv`, 카메라 판독값 `ocr.csv`, 선택 구간의 `changes_adc.csv` 또는 `changes_estimate.csv`를 저장합니다. 비어 있는 스트림은 생략합니다. 새 비교를 시작하기 전에 저장하세요.

Arduino 줄 수신 시각과 카메라 프레임 수신 시각에 같은 PC의 monotonic clock을 사용합니다. 각 줄에 ±150 ms 이내의 가장 가까운 미사용 프레임을 연결합니다. Offset은 카메라 시각에서 Arduino 시각을 뺀 값입니다. 판독 실패, 미대응 또는 Arduino 간격 1.25초 초과 시 해당 악력 변화량을 비웁니다. 피어슨 r은 쌍별 유효 표본 n이 3개 이상이고 양쪽에 변동이 있을 때만 표시합니다.

이 비교는 센서의 실제 측정 시작 시각, LCD 갱신 지연, USB 지연을 보정하지 않습니다. 스케치의 500 ms 지연과 채널별 순차 측정으로 초당 2줄 미만이므로 급격한 힘 변화가 누락될 수 있습니다. 여러 번 독립적으로 측정해 결과를 확인하세요.

## Register DYNO-200 digit templates

Connect the camera in DYNO-200 mode and open **Digit templates**. When all
digits are clear, choose **Freeze LCD**. Only the registration preview pauses.
Check the four binary slots and the backlight setting. Enter the value on the
device with two decimal places and choose **Save templates**. For 5.20 the
tens slot is blank. For 16.45 all four slots are saved. Use **Resume live**
to discard a poor preview. **Undo last save** excludes the latest registration
made in this run without deleting the underlying images.

The tab shows the local storage folder and counts for each backlight state.
Collect several different examples per digit per state, especially 1, 7, 5
and 9. The matcher uses the latest 12 examples per digit in the current light
group. It needs at least two distinct digit classes to compare. A template
vote must agree with the segment decoder or an unambiguous SSD Plus result.
The debug dialog shows the template candidate and similarity score. Scores
are not calibrated probabilities. Evaluate with separate recordings.

## DYNO-200 인식과 사진 선별

**실시간 측정 → 자동 인식 → DYNO-200**에서 다음 기능이 자동으로 동작합니다.

- 기본 CNN이 숫자를 읽지 못하면 같은 사진에서 좌우 1·2%, 위아래 3%씩 위치를 옮겨 재검사합니다. 조명이 꺼져 있고 두 결과만 일치하면 Retinex 조명 보정으로 한 번 더 확인합니다. 신뢰도 90% 이상인 결과가 세 번 이상 일치하고 다른 고신뢰 결과와 충돌하지 않아야 채택합니다. 재검사 때문에 실제 처리 간격이 길어질 수 있습니다.
- LCD 외곽선을 놓치면 직전의 신뢰도 높은 화면에서 테두리 특징점을 최대 3회까지 추적합니다. 숫자는 매번 새 영상에서 읽습니다. 이전 값을 복사하지 않습니다.
- **미인식 사진 추가 수집**은 기본으로 켜져 있습니다. LCD가 검출되고 숫자 판독이 실패한 경우 정규 저장 사이에 초당 최대 한 장을 더 저장합니다. 추가 사진은 CSV에서 `extra_miss=True`로 표시하며 AVI에는 넣지 않습니다. 저장이 밀리면 사진을 생략해도 OCR 시도는 기록합니다.

**측정 기록 검토 → 일괄 입력 대상**에서 **부족한 숫자만** 또는 **미인식 사진만**을 선택하고 **정답 일괄 입력**을 누르세요. 중복, 흐림, 대비 부족으로 분류된 사진은 일괄 입력에서 제외하되 원본은 유지합니다. 미인식 목록에는 LCD 사진이 있는 검토 후보만 포함됩니다.

전체 목록의 정답 중 LCD 사진이 남아 있는 숫자를 자릿수별로 집계합니다. 기본 목표는 각 숫자 50개입니다. OCR 추정값은 사진 정렬에만 쓰고 사용자가 확인한 정답만 집계합니다. 정답을 저장해도 모델이 자동으로 재학습되지는 않습니다.

## 측정 기록 목록

**측정 기록 검토** 탭에서 프로젝트 폴더와 실행 폴더에 있는 `DYNO_날짜_시간_마이크로초` 기록을 최신순으로 볼 수 있습니다. 다른 위치의 측정 폴더는 **기록 열기**로 한 번 열면 같은 상위 폴더의 기록도 이후 목록에 표시됩니다. 행을 클릭하면 그래프와 사진 검토 화면이 열립니다.

측정 시간은 첫 프레임부터 마지막 프레임까지의 경과 시간으로 일시정지도 포함합니다. 인식률은 전체 OCR 시도 중 숫자가 기록된 비율이며 실제 정답과 일치하는지는 사진 검토에서 확인하세요. 새 기록은 `ocr.csv`, 이전 기록은 `samples.csv`를 사용합니다.

## Capture and review OCR data

1. Connect the camera. Choose **기록 시작** and a destination folder.
   Each session gets its own timestamped directory. Start with a short clip.
   Full unmirrored camera frames are saved as lossless PNGs, including the
   background. High resolution recordings can use significant disk space.
2. Record separate trials with the backlight on and off, including rising
   and falling values. Pause stops saving while the chart continues.
   **종료 및 저장** finishes writing queued images and opens the session
   in the **측정 기록 검토** tab. Capture also stops on camera disconnect.
3. **ocr.csv** logs completed OCR attempts during recording, including
   failed LCD searches. **samples.csv** indexes saved photos only.
   **preview.avi** is optional and plays saved photos at the selected rate.
   Use received_monotonic for timing, as processing delays and pauses
   are not represented by the AVI playback rate.
4. In **OCR review**, type the actual displayed value and press Enter.
   Mark genuinely illegible frames **Unreadable**. Label readable frames
   even when OCR failed. Labels are saved separately in **labels.json**.
   Reopen a directory with **Open session** and navigate by sample number.
5. **Valid** counts accepted readings over all saved samples. **Exact**
   and **Wrong** use all numeric labels as their denominator. **Missing**
   counts labeled images without an accepted reading. Choose **Export
   review.csv** for an updated index with actual_kgf and outcome columns.
   Hold out whole recording sessions for future model validation to avoid
   training on neighboring frames of the same trial.

## Camera settings

Mirror is on by default and remembers your choice. It flips the live view and
overlay together. Manual selection maps back to the original camera frame.
OCR, the LCD crop and debug images stay in the original orientation.

After connecting, open Settings. Set resolution, focus, exposure, brightness
or contrast and press Apply. Turn off the corresponding automatic control
before entering a manual focus or exposure value. Reload reads the device
values. Driver support and ranges vary. Changing resolution returns manual
selection to Auto LCD.

LCD threshold updates Auto LCD immediately. Zero uses automatic thresholding.
For a lit display the threshold applies to channel intensity. For an unlit
display it applies to local contrast. Save preset stores the current settings
for the selected camera. Use Load preset and Apply to restore them.

## Reading the LCD

Connect the webcam and show the entire LCD anywhere in the camera view.
Auto LCD looks for a green or cyan backlight, then for a dark display with a
lighter bezel. The default OCR interval is 0.05 seconds (up to 20 requests
per second). Busy ticks and previously processed frames are skipped.
The bottom status bar shows completed OCR frames per second (OCR) and
accepted readings per second (Valid), averaged over up to five seconds.
LCD searches without a detected display do not count as OCR completions.
The green rectangle follows the detected display. Keep the digits visible
and roughly horizontal. The decoder assumes dark seven-segment digits and
a visible decimal point. A missed dot can turn a decimal into an integer.
The provisional accepted range is 0–200 kgf.

Live shows the current reading. Stable means at least three of the last five
samples agree within tolerance. Segment score describes how clearly strokes
match the on/off pattern. It is not a probability of correctness.
Auto LCD defaults to DYNO-200. It reads four digit positions relative to
the detected LCD. Only the tens position may be blank. The last two digits
are always hundredths, so 520 means 5.20 and 1645 means 16.45.
This mode assumes 0.00–99.99 kgf. Without a supporting template match,
conflicting SSD Plus results are withheld. When neither SSD Plus nor
templates support the reading the segment score must reach 0.80.
Check the raw readings in OCR debug images.

The separate Tesseract SSD Plus mode reads grayscale and binary
versions of the detected display. Each candidate needs a visible decimal
point, one or two fractional digits, and a Tesseract score of at least 50/100.
Conflicting valid readings are withheld. The threshold is provisional.
Use OCR debug images to inspect both raw outputs. For integer displays
select OpenCV under Auto LCD engine. For other displays,
choose Manual EasyOCR and drag around the digits. Auto LCD resumes automatic
search. Only manual mode needs the optional EasyOCR installation.

The unmodified [SSD Plus model](https://github.com/Shreeshrii/tessdata_ssd)
is bundled with its Apache 2.0 license in `src/grip_force_analyzer`.
The Windows Python 3.12 environment uses the tesserocr wheel. To update an
existing environment run `python -m pip install -e .` inside it.

## Windows 11 setup

Install Python 3.10 or newer for the base app. For EasyOCR on Windows, use
Python 3.10–3.12 (the current PyTorch Windows support range), then run these
commands in PowerShell from this directory. The package installs PySide6 and
OpenCV:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e .
python -m grip_force_analyzer.main
```

The `grip-force-analyzer` command is also installed by the editable package.

For manual EasyOCR, install CPU PyTorch and torchvision first using the command
generated by the [official PyTorch selector](https://pytorch.org/get-started/locally/)
(choose Windows, Pip, Python, and CPU), then install EasyOCR:

```powershell
python -m pip install torch torchvision
python -m pip install -e ".[ocr]"
```

EasyOCR downloads its model weights the first time OCR is initialized, so that
first initialization needs an internet connection.

## Project layout

```text
src/grip_force_analyzer/
  main.py                 Application entry point
  camera.py               OpenCV camera discovery and capture threads
  ocr.py                  LCD image preprocessing and EasyOCR worker
  ui/main_window.py       Main window and initial workflow layout
```

## DYNO-200 자동 수집과 일괄 라벨링

기존 Windows PowerShell 환경에서는 프로젝트 폴더에서 실행합니다.

```powershell
$env:PYTHONPATH = "src"
.\.venv312\Scripts\python.exe -m grip_force_analyzer.main
```

1. **실시간 측정**에서 카메라를 연결하고 **자동 인식**과 **DYNO-200**을 선택합니다.
2. **사진 저장 속도**는 초당 5장, **영상도 저장**은 꺼짐이 기본입니다. **기록 시작**으로 저장 위치를 선택하고 먼저 10초 정도 측정하세요. 전체 화면과 감지된 LCD가 PNG로 저장되므로 주변의 민감한 정보와 디스크 여유를 확인하세요.
3. **인식 주기**와 **사진 저장 속도**는 별개입니다. 저장 대기 사진이 12장에 이르면 추가 사진만 생략합니다. 지연이 잦으면 다음 기록에서 초당 2장이나 1장을 선택하세요. 실제 디스크 공간이 부족하면 기록이 중단될 수 있습니다.
4. **종료 및 저장** 후 **측정 기록 검토 → 그래프 확대**에서 기록 중 완료된 OCR 결과를 확인합니다. `ocr.csv`에는 UTC와 monotonic 시각 및 인식 실패도 남습니다. `image_status`는 사진 저장(saved), 저장 주기에 따른 생략(interval), 지연에 따른 생략(busy)을 구분합니다. `samples.csv`는 저장된 사진 목록이며 이전 기록은 이 파일로 그래프를 표시합니다.
5. **정답 일괄 입력**에서 최대 8장씩 실제 LCD 값을 입력합니다. `520`은 5.20, `1645`는 16.45, `5`는 5.00입니다. **Enter**로 이동하고 제안이 맞으면 **인식값 사용**을 누릅니다. 판독 불가는 `X`, 보류는 빈칸입니다.
6. **저장 후 다음 묶음**을 누르면 `labels.json`에 저장됩니다. **기록 열기**로 이어서 검토하거나 **검토 결과 내보내기**로 결과를 내보낼 수 있습니다.

저장 스레드가 `review_status`에 candidate, no_lcd, low_contrast, blur, duplicate 중 하나를 기록합니다. 최근 후보 12장과 비교하며 조명이나 OCR 값이 다르면 따로 남깁니다. 필터는 보조 수단이므로 제외된 장면도 개별 검토할 수 있습니다. 기존 세션은 LCD 이미지가 있는 모든 미입력 행이 후보입니다. 후보만 라벨링한 결과로 전체 인식률을 추정하면 편향될 수 있습니다.

숫자별 개수는 현재 세션의 정답 기준입니다. 라벨을 저장해도 모델이 자동으로 바뀌지 않습니다.

## DYNO-200 숫자 인식

실시간 측정은 기본 0.033초 간격으로 최신 프레임을 요청합니다. 실제 처리량은 카메라와 PC에 따라 달라집니다. 하단의 OCR/s와 Valid/s에서 처리량과 유효 판독 수를 확인하세요. 저장이 밀리면 0.05초 또는 0.1초로 늘려 보세요. 디버그 창과 Digit templates 탭을 닫아 두면 CNN이 판독한 프레임의 확대 및 추가 분석을 생략합니다.

그래프의 **Bridge gaps ≤ 0.25 s**는 기본적으로 꺼져 있습니다. 켜면 누락 구간 양쪽의 실측값 간격이 0.25초 이내일 때만 주황색 점선으로 연결합니다. 이 선은 화면용 선형 보간이며 AI 예측이 아닙니다. 마지막 실측값 이후에는 선을 연장하지 않습니다. 원본 값, 저장 파일, 최고값에는 보간을 적용하지 않습니다.

카메라를 연결하고 **Auto LCD → DYNO-200 · Digit CNN**을 선택합니다. 앱은 함께 제공되는 `dyno_digits.npz`를 NumPy로 실행합니다. 실시간 판독에 PyTorch를 설치할 필요는 없습니다. **OCR debug images**의 **Digit CNN**에서 소수점을 제외한 숫자와 점수를 확인할 수 있습니다. 예를 들어 130은 1.30 kgf입니다. 점수는 실제 정답률을 뜻하지 않습니다.

네 자리 중 첫 자리만 공백을 허용합니다. 원본 LCD의 명암을 보정한 뒤 각 숫자의 획과 CNN 출력을 비교합니다. 백라이트가 켜져 있고 가운데 획이 불명확하면 녹색 채널을 추가 확인합니다. CNN이 보류하면 기존 판독기와 템플릿 등의 일치 여부를 확인합니다. 기존 Digit templates 등록은 계속 사용할 수 있습니다.

### 그래프 상세 보기

- **Data collection → Graph details** 또는 실시간 그래프 더블클릭으로 최근 최대 60초를 별도 창에 고정합니다. 카메라와 데이터 수집은 계속됩니다. **Refresh snapshot**을 누르면 최신 구간으로 갱신됩니다.
- **OCR review → Graph details**는 열린 세션의 전체 기록을 표시합니다. 다른 세션은 **Open session**에서 선택하세요. 촬영 당시의 OCR 결과를 사용하므로 모델 변경이나 정답 입력이 과거 그래프를 바꾸지 않습니다.
- 좌우 드래그로 구간 확대, 마우스 휠로 포인터 중심 확대·축소, 아래 스크롤바로 시간 이동이 가능합니다. 더블클릭 또는 **Full range**로 전체 구간으로 돌아갑니다. 세로축은 보이는 값에 맞춰 자동 조정되며 **Start Y at zero**로 0부터 볼 수 있습니다.
- 상단은 보이는 구간의 길이, 유효 판독 수, 최솟값, 최댓값, 첫 유효값에서 마지막 유효값까지의 변화량입니다. 포인터를 움직이거나 그래프를 클릭하고 ← → 키를 누르면 개별 시각, kgf, 직전 샘플과의 차이를 볼 수 있습니다. **Missing**은 판독에 실패한 시점입니다.
- 시간축은 첫 샘플의 카메라 수신 시각을 0초로 둡니다. 누락된 판독값은 통계에 포함되지 않습니다. **Bridge gaps**의 점선은 화면 표시용입니다.

### 개발용 학습 및 비교

프로젝트 루트에서 `PYTHONPATH=src`를 설정한 상태로 아래 예시의 세션 경로를 바꿔 실행합니다. 학습 명령은 앱에 포함된 가중치를 교체하므로 필요하면 먼저 백업합니다. 앱을 다시 실행하면 새 가중치가 반영됩니다.

```powershell
# 저장된 LCD 이미지에서 기존 로그와 CNN 단독 결과 비교
python train_digits.py --evaluate .\DYNO_validation
# 학습 시에만 PyTorch 필요
python -m pip install torch
python train_digits.py .\DYNO_training --templates "C:\path\to\dyno-templates" --evaluate .\DYNO_validation
```

학습에는 정답이 있는 후보와 선택한 템플릿, 합성 7세그먼트 이미지를 사용합니다. 학습과 평가에는 서로 다른 측정 세션을 사용하고 평가용 이미지는 템플릿에 등록하지 마세요. `--evaluate`는 저장된 LCD를 이용한 CNN 단독 비교입니다. 카메라 탐지 및 기존 판독기를 포함한 최종 성능은 새 세션을 수집하여 확인합니다.

## Development plan

1. Project structure and basic GUI
2. Webcam preview and camera selection
3. LCD ROI selection and OCR (current)
4. Arduino serial connection and configurable parsing
5. Monotonic-clock timestamps and CSV collection
6. Live and post-session plots
7. Calibration regression and validation analysis
