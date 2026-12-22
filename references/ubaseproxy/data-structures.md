# UBASEPROXY Data Structures

## Applies-To
- design.data-structures / develop.implement / review

## Device State
- 私有设备结构持有auxiliary device引用和状态位。
- 状态至少覆盖INVALID、INITED、REMOVING、DISABLED。
- INVALID必须为零值，确保清零分配后的初始状态可判定。
- DISABLED用于remove防重入；状态读写必须使用适当的bit operation或锁。

## Ownership
- 私有数据由`devm_kzalloc`分配，生命周期绑定到device。
- probe通过`dev_set_drvdata`发布，remove通过`dev_get_drvdata`读取。
- 非导出私有结构不得添加KABI预留字段。

## Required-Checks
- [ ] 所有字段均有明确所有者和生命周期
- [ ] probe失败不会留下已发布的半初始化对象
- [ ] remove并发路径不会重复释放