#!/bin/zsh
# 跑 Mac 版的单元测试，含首页工作量预算（docs/design/performance.md §3.1）；CI 与本机用同一条命令。
# 用法：mac-unit-tests.sh [-only-testing:MovieClawMacTests/某个测试类]
# 不需要登录、不发送输入；测试宿主用单独的 Bundle ID，不碰本机已装 App 的设置。固定编 Debug：计数只在 Debug 里有。
# 可选环境变量：MC_DERIVED（DerivedData 目录，默认与 ci-build.sh 的 Mac 编译共用，省一次全量编译）；
# MC_OPTIMIZED=1 开整模块优化再跑：有的错误只在优化后才出现，Debug 下测试全绿（#1462 让首页各行取不到数据）
set -euo pipefail
cd "$(dirname "$0")/.."
(( $# )) || set -- -only-testing:MovieClawMacTests
[[ -n ${MC_OPTIMIZED:-} ]] && set -- SWIFT_OPTIMIZATION_LEVEL=-O SWIFT_COMPILATION_MODE=wholemodule "$@"

scripts/prepare-project.py
mkdir -p build-ci
log="build-ci/MovieClawMacTests.log"
echo "编译并运行 Mac 单元测试，完整日志：$log …"
if ! xcodebuild -project MovieClaw.xcodeproj -scheme MovieClawMac -configuration Debug \
  -destination "platform=macOS,arch=arm64" -derivedDataPath "${MC_DERIVED:-build-ci/DerivedData-MovieClawMac}" \
  -clonedSourcePackagesDirPath "${MC_SPM:-$HOME/workspace/.mc-ios-spm}" -packageAuthorizationProvider netrc -onlyUsePackageVersionsFromResolvedFile \
  MC_BUNDLE_ID_PREFIX=io.movieclaw.unittest CODE_SIGN_STYLE=Manual CODE_SIGN_IDENTITY=- DEVELOPMENT_TEAM= ENABLE_HARDENED_RUNTIME=NO \
  COMPILER_INDEX_STORE_ENABLE=NO DEBUG_INFORMATION_FORMAT=dwarf \
  "$@" test >"$log" 2>&1; then
  grep -E "✘|recorded an issue|error:|TEST FAILED" "$log" | grep -v "NSCocoaErrorDomain" | head -60 || true
  echo "----- 日志末尾 -----"
  tail -20 "$log"
  exit 1
fi
grep -E "Test run with" "$log"
