# 自动化编程 → 生产就绪：差距分析

> 基于 haoyongtools 项目的实际部署经验，记录自动化编程生成代码中存在的生产环境缺陷。
> 供 ai-company 项目改进自动化编程的输出质量。

**项目**: haoyongtools（好用工具）
**分析时间**: 2026-05-25
**技术栈**: Spring Boot 17 + Vue 3 + Docker + Jenkins + 阿里云 ACR

---

## 一、安全类缺陷（上线即风险）

### 1.1 管理端点无鉴权
- **问题**: ErrorReportController GET `/api/error-reports` 标注为"管理后台使用"但无任何鉴权
- **自动化应做**: 管理类端点默认添加 `@PreAuthorize` 或独立的 admin key 校验
- **实际修复**: 引入 `adminKey` 概念，admin 端点强制校验

### 1.2 API Key 时序攻击
- **问题**: `ApiKeyAuthFilter` 用 `String.equals()` 比较 API Key，存在时序攻击风险
- **自动化应做**: 敏感字符串比较使用 `MessageDigest.isEqual()` 恒定时间比较
- **实际修复**: 改为 `byte[]` + `MessageDigest.isEqual()`

### 1.3 文件上传仅检查 Content-Type
- **问题**: AI 图片上传只校验 `Content-Type` header，可伪造上传恶意文件
- **自动化应做**: 文件上传必须同时校验 magic bytes（文件头签名）
- **实际修复**: 添加 PNG/JPEG/WebP/BMP 文件头校验

### 1.4 CORS 允许 `*` 通配符
- **问题**: 代码注释中标注 "Forbidden: Access-Control-Allow-Origin: *" 但没有代码级别强制
- **自动化应做**: CORS 配置应从环境变量读取白名单，硬编码拒绝 `*`

---

## 二、生产隔离缺陷

### 2.1 缺少生产 Profile
- **问题**: 只有 `application.yml`，没有 `application-prod.yml`
- **影响**: Swagger UI、H2 Console、Actuator 全量端点在生产环境暴露
- **自动化应做**: 自动生成 `application-prod.yml`，生产环境禁用：
  - `springdoc.api-docs.enabled: false`
  - `springdoc.swagger-ui.enabled: false`
  - `management.endpoints.web.exposure.include: health`（仅 health）
  - `spring.h2.console.enabled: false`
  - `spring.jpa.hibernate.ddl-auto: none`（不用 update）
  - `logging.level.root: WARN`

### 2.2 Dockerfile 健康检查依赖不存在的命令
- **问题**: `HEALTHCHECK CMD curl -f ...` 但 JRE 基础镜像没有 curl，健康检查永远失败
- **自动化应做**: Dockerfile runtime 阶段安装 curl，或改用 `wget`（alpine 默认有），或用 Java 健康检查方式

### 2.3 Nginx 未屏蔽开发端点
- **问题**: 反向代理把 `/swagger-ui/`、`/v3/api-docs`、`/actuator/`、`/h2-console` 全部透传到后端
- **自动化应做**: Nginx 配置模板区分 dev/prod，生产版本对这些路径 `return 404`

### 2.4 Docker 网络未做端口隔离
- **问题**: 虽然用了 `expose` 而非 `ports`，但缺少显式说明
- **自动化应做**: 生成 docker-compose 时注释说明为什么用 `expose`（仅内部网络可达）

---

## 三、SEO 和内容缺陷

### 3.1 工具页面 SEO 未注入
- **问题**: `tools.ts` 定义了每个工具的 `meta.title` 和 `meta.description`，但路由守卫只设了静态 `document.title`
- **影响**: 搜索引擎收录的都是同一个标题"好用工具"
- **自动化应做**: 路由守卫自动读取工具配置注入 `<title>`、`<meta description>`、Open Graph、Twitter Card

### 3.2 缺少 Open Graph / Twitter Card
- **问题**: `index.html` 无 OG 标签，社交分享无预览
- **自动化应做**: `index.html` 模板包含 OG 默认标签，路由守卫动态更新

### 3.3 Footer 链接 404
- **问题**: 链接到 `/about`、`/privacy`、`/terms` 但页面和路由都不存在
- **自动化应做**: 如果模板有链接，必须同时生成对应页面和路由

### 3.4 非法 AI 声称
- **问题**: `ai-upscale`（Canvas 双线性插值）和 `ai-cartoon`（Canvas 滤镜）标注为 AI 工具
- **影响**: 误导用户，法律风险
- **自动化应做**: 纯前端 Canvas 实现的工具不应声称 AI，应标注为"智能"或放到非 AI 分类

---

## 四、前端工程化缺陷

### 4.1 暗色模式未实现
- **问题**: 有完整的 CSS 变量体系但只有亮色方案
- **自动化应做**: 生成 CSS 变量时同步生成 `[data-theme='dark']` 方案 + 切换 composable

### 4.2 大型依赖未拆分
- **问题**: heic2any (1.35MB)、pdf-lib (878KB)、onnxruntime-web (397KB×2) 全部打进主包
- **自动化应做**: `vite.config.ts` 的 `manualChunks` 应自动拆分大于 200KB 的第三方库

### 4.3 工具页无导航返回
- **问题**: 工具详情页没有面包屑或返回按钮，用户只能用浏览器后退
- **自动化应做**: 工具详情页模板应包含面包屑导航 `首页 / 分类名 / 工具名`

### 4.4 Footer 用 `<a href>` 而非 `<router-link>`
- **问题**: 导航链接用 `<a href>` 导致全页刷新
- **自动化应做**: Vue SPA 项目中所有站内链接必须用 `<router-link>`

---

## 五、CI/CD 缺陷

### 5.1 未生成 Jenkinsfile
- **问题**: 自动化编程只生成了代码和 Dockerfile，没有 CI/CD 流水线
- **自动化应做**: 识别到 Dockerfile 存在时，自动生成 Jenkinsfile 模板

### 5.2 未区分开发/生产 docker-compose
- **问题**: 只有一个 `docker-compose.yml`，混合了 build context 和运行时配置
- **自动化应做**: 生成两个文件：
  - `docker-compose.yml` — 开发用（build context + 热重载）
  - `docker-compose.prod.yml` — 生产用（远程镜像 + 固定配置）

### 5.3 缺少 .env.example
- **问题**: 环境变量没有示例文件，部署时不知道需要配什么
- **自动化应做**: 自动生成 `.env.example` 列出所有环境变量及说明

---

## 六、后端架构缺陷

### 6.1 无异步处理
- **问题**: AI 图片处理直接在请求线程中同步执行，长时间占用 Tomcat 线程
- **自动化应做**: 耗时操作应使用 `@Async` 或消息队列，返回任务 ID 轮询结果

### 6.2 限流策略单一
- **问题**: 全局统一限流（60次/分），AI 接口和普通接口无区分
- **自动化应做**: 根据端点类型生成不同限流配置（AI 接口更严格）

### 6.3 错误码不完整
- **问题**: 部分异常场景没有对应的 ErrorCode（如文件内容不匹配用 INVALID_IMAGE 模糊覆盖）
- **自动化应做**: 错误码应覆盖所有业务异常场景

---

## 七、改进建议优先级

| 优先级 | 类别 | 改进项 |
|--------|------|--------|
| P0 | 安全 | 文件上传 magic bytes 校验、API Key 恒定时间比较 |
| P0 | 隔离 | 自动生成 prod profile（禁用 Swagger/Actuator/H2） |
| P0 | 安全 | Nginx 模板默认屏蔽管理端点 |
| P1 | SEO | 路由守卫自动注入 meta/OG/Twitter Card |
| P1 | 工程 | 大型依赖自动拆分 manualChunks |
| P1 | CI/CD | 自动生成 Jenkinsfile + docker-compose.prod.yml |
| P2 | 体验 | 自动生成暗色模式 CSS 变量 |
| P2 | 内容 | Footer 链接必须配套页面和路由 |
| P2 | 架构 | 耗时操作异步化 |

---

## 八、自动化编程应内置的检查清单

在代码生成完成后，自动执行以下验证：

```
□ application-prod.yml 是否存在且禁用了 Swagger/Actuator/H2 Console？
□ Dockerfile 健康检查命令是否在 runtime 镜像中可用？
□ Nginx 配置是否屏蔽了 /swagger-ui/ /api-docs /actuator/ /h2-console？
□ 文件上传是否同时校验 Content-Type 和 magic bytes？
□ API Key / Token 比较是否使用恒定时间算法？
□ Footer / 导航链接是否都有对应的页面和路由？
□ meta.title / description 是否动态注入到 document head？
□ 第三方依赖 >200KB 是否已配置 manualChunks？
□ CI/CD 流水线文件是否已生成？
□ 站内链接是否使用框架路由组件（router-link / Link）而非 <a href>？
□ CORS 配置是否从环境变量读取且拒绝 * 通配符？
□ 敏感配置（密钥、密码）是否全部通过环境变量注入？
```
