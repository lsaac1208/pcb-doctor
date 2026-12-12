# XIAO BLE Sense v1.1 固件 × 硬件 5 判例公开复现说明

因编译产物（`zephyr.elf` / `zephyr.bin` / 原始工程目录）未直接入库，外部评委与开发者可通过 GitHub Release 附带的只读复现归档验证全部 5 组交叉判例。

## 1. 归档校验信息

- Release 下载页面：<https://github.com/lsaac1208/pcb-doctor/releases/tag/v0.6.2>
- 文件名：`xiao-sense-firmware-review-bundle.tar.gz`
- SHA-256：`e6eae9709ad8a8558861ad6ad3eae3873aa726cf291158abf24080dcffc5e964`

## 2. 一键重放命令

```sh
python3 -m pip install -e '.[firmware]'
mkdir -p /tmp/xiao-bundle
tar -xzf xiao-sense-firmware-review-bundle.tar.gz -C /tmp/xiao-bundle
python3 -B examples/xiao-sense/replay.py /tmp/xiao-bundle/firmware-review
```

## 3. 本次实测输出（退出码 `0`）

```text
原厂设计  pass
固件选到排针  fail  FW-SDA  FW-SCL
待烧录文件错版  fail  FW-IMAGE
订单少了 IMU  fail  FW-BOM-U3
驱动地址错误  fail  FW-ADDRESS
```
