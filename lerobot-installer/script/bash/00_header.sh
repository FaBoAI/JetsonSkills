#!/usr/bin/env bash
# JetPack 7.2 / Jetson Orin / CUDA 13.2 / Conda Python 3.13
# LeRobot 0.6.0 installer (共通基盤 + LeRobot固有処理)。
# v13: 共通基盤を common/bootstrap_conda_cuda_opencv_pytorch.sh へ分離し、
#      jetracer-installer と共有する。pip wheelのERRトラップ処理も統一。
