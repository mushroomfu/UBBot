# UBASEPROXY Workflow Policy

## Applies-To
- ub-leader横切编排

## Policy
- 测试时机：post-dev。
- UT协议：per-case-recompile；每新增一个case后全量重编和运行。
- 本地UT使用mockcpp、GTest和cmake/make/ctest。
- 内核模块编译与目标硬件功能测试必须在具备相应环境时分别记录，不得互相替代。
- closeout必须区分已完成的远程编译与尚未执行的硬件probe/remove测试。
- archive仅在delta、测试、审查和工作流报告状态一致后执行。

## Pitfalls
- 用模块编译通过替代硬件功能测试。
- workflow_report与test_report记录不同的verify状态。