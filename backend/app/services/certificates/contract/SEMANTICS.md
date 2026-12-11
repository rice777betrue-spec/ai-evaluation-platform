# xy-cert/1 C2 — offline candidate

管理域 `/access/v1` 与xy-eval/2完全分离；同18443同指定IP；首次预置的长期信任/enrollment是前提，不是此接口可自授予的权利。具体代码接入等待双端C2原字节确认。

## Roles and authorization

预登记deployment_id和slot_id。slot固定role=server/model/business/maintenance、允许的维护身份、scope、来源和SAN。model/business scope为project/target/binding/mode/environment五字段；server/maintenance scope=null。请求不能变更这些信息。slot是一份TLS凭据，不是第二业务对象；同scope双pin映射到同endpoint和账本。

管理操作仅maintenance认证可用；model/business不得prepare/commit/confirm/retire/abort/revoke/status。唯一例外是GET自己候选轮换的proof，只返回本次随机确认值，不授权任何管理写入。maintenance不得调用eval执行/会话。TLS链、期限、撤销、源IP以及精确授权每次HTTP复核。未认证或错范围403，不能从错误体泄露PEM、scope列表或秘密。

## Operations

所有JSON使用schema对应kind和wire_version。Content-Type application/json，UTF-8，body<=256KiB，禁止重复键/NaN/Infinity、压缩/重定向。JSON canonical为sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False的UTF8；无签名数值浮点字段。字节原件和语义摘要分别记录，不改C2 canonical。

| Method/path | Kind | Response |
|---|---|---|
| GET /status | 无body | status 200 |
| POST /rotations | prepare | rotation 201(首次)/200(原语义重放) |
| GET /rotations/{id} | 无body | rotation 200 |
| POST /rotations/{id}/commit | commit | rotation 200 |
| GET /rotations/{id}/proof | 无body | proof 200 |
| POST /rotations/{id}/confirm | confirm | rotation 200 |
| POST /rotations/{id}/retire | retire | rotation 200 |
| POST /rotations/{id}/abort | abort | rotation 200 |
| POST /revocations | revoke | revocation 200 |

路径id与body一致；精确deployment校验。schema严格不接受额外字段。problem分别使用400 invalid_request、403 not_authorized/revoked、404 not_found、409 conflict/not_ready、422 verification_failed/expired、503 storage_error；错误中不放敏感输入。

## Prepare / commit / proof / confirm / retire

prepare检查expected_generation和expected_trust_generation CAS，slot内最多一个未退役事务。rotation_id全局不可复用到另一操作。client/maintenance CSR由中台生成并持钥，server的csr_pem=null由设备本地生成key/CSR；返回CSR由签发helper校验固定身份/用途/SAN。generation单调分配，abort不复用已发放代次。prepared不改变active。

commit的叶与prepare CSR公钥匹配、链到既有受信根、用途和固定SAN合法、当前有效、叶<=90天且不越链策略期限。issuer_chain_pem只能是签发链，不能因此加入未知根。根更换使用另行批准的离线签名enrollment迁移，不由业务/日常维护身份任意加根。trust_generation为预置/迁移信任包的独立版本，issuer换成同根合法链不必视作新根。

commit持久发布新代以及有界旧代，overlap_until=min(old.notAfter,commit_time+7d)。两端各本地原子，跨机用持久收据恢复，不宣称分布式原子。同rotation_id相同操作体可幂等重放；不一致409，不重复签发、不产生第二key。设备重启恢复仍用已保存pending key/CSR，不因重试重新生成。

proof必须发生在候选新TLS认证路径：client/maintenance候选叶精确匹配该slot/candidate pin；server由授权maintenance以新server SSLContext握手，设备记录当前连接的server context generation。创建一次随机256位proof_token并持久绑定rotation/candidate；普通旧叶不得索取新proof。中台还独立核TLS握手实际server叶和链。proof token只用于本次confirm，不能发题或改变身份。

confirm须由授权maintenance提交设备已记录的proof_token；不能以请求体自报“我验证了新pin”替代真实握手。server/maintenance轮换优先，随后model/business；维护身份换代也走此流程。confirmed后可retire，确认成功后尽早退旧，最迟overlap_until。系统时钟超过旧截止须逐HTTP拒旧，即便后台retire任务没运行。旧长连接与TLS恢复不能绕过。

abort仅prepared可用，删除候选私钥需在持久标记后安全清理，不删审计。committed不自动abort；查原id继续确认或由受控恢复处理，不能回到已过期/已撤销旧代。retire可幂等重复但不能复活旧代。revoke generation=null撤销整个slot授权，否则撤销指定代；command_id幂等，撤销不可被普通renew/rollback恢复。

## Durability and safety

请求处理与持久状态失败时fail closed；生成/提交回执不明先GET原rotation_id，不靠新id绕过。管理调用建议每次4秒预算，预算不等于签发/热更必须完成；采用持久可查询的短操作，慢实现不得伪造成功。业务4秒+原键2秒规则不改，管理协议不沿用业务request_id/control_id。

hot TLS只换acceptor/context；绝不LiveService.close、runner.cleanup、重建Voice/Worker/TTS/endpoint/账本。IP无SNI必须支持，短暂新连接重连间隙可观测；在途已发题只查原键，不因证书变化重新执行。

签发helper独立受限本机IPC，不开LAN；本轮测试只有临时证书/临时库/loopback，不安装真实根、换现役叶、连接设备或8112。长期根10年/issuer3年，提前12/6个月低频运维；叶90/30，启动+12小时检查，失败小时级退避，全部信任过期只受控恢复。

## C2 activation recovery clarification

commit先持久记录committing意图，再更新TLS acceptor/授权快照，真正激活并持久确认后才committed。4秒预算内未完成返回202 rotation(state=committing或recovering)，客户端仅GET原rotation；状态不明不得谎报prepared/committed。崩溃恢复继续原意图/同key，不能重新生成密钥或代次。GET /status在激活状态未能确认时503 not_ready；GET rotation仍可读原状态。abort只prepared，不允许committing/recovering；这些状态也占用slot。candidate_generation严格大于expected_generation，不要求加一（abort烧掉预留代次）。

server proof必须从该请求实际ssl_object.context映射出候选server generation，不能用全局current替代旧连接。proof_token是敏感的一次轮换确认材料，不导出公开日志/夹具归档（结构样例的固定b*64非实际token）。
