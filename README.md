# Krita to PSD - Alpha Inheritance Converter

将 Krita 的 **Alpha Inheritance（继承透明度）** 属性转换为 Photoshop 的 **Clipping Mask（剪贴蒙版）**。

## 背景

Krita 导出 PSD 时，图层的像素数据和基本属性（不透明度、混合模式等）会被保留，但 **Alpha Inheritance** 属性会丢失。这个工具通过读取原始 `.kra` 文件，将该属性同步到导出的 `.psd` 文件中。

## 安装

### 方式一：使用 requirements.txt（推荐）

```bash
# 克隆或下载项目后
pip install -r requirements.txt
```

### 方式二：手动安装

```bash
pip install psd-tools
```

## 使用方法

### 基本用法

```bash
# 1. 在 Krita 中保存 .kra 文件
# 2. 在 Krita 中导出 .psd 文件
# 3. 运行工具

python krita_to_psd.py input.kra input.psd
```

### 命令行参数

```
python krita_to_psd.py <kra_file> <psd_file> [options]

参数:
  kra_file      Krita 源文件路径 (.kra)
  psd_file      导出的 PSD 文件路径 (.psd)

选项:
  --dry-run     预览模式，只显示将要修改的内容，不实际修改文件
  --no-backup   不创建备份文件（默认会创建 .psd.bak）
  -h, --help    显示帮助信息
```

### 示例

```bash
# 预览将要修改的图层
python krita_to_psd.py artwork.kra artwork.psd --dry-run

# 应用修改（自动创建备份）
python krita_to_psd.py artwork.kra artwork.psd

# 应用修改（不创建备份）
python krita_to_psd.py artwork.kra artwork.psd --no-backup
```

## 工作原理

### 1. KRA 文件格式

`.kra` 文件本质是一个 ZIP 压缩包，包含：
- `maindoc.xml` - 图层结构和属性定义
- `*/layers/*` - 图层像素数据
- `mergedimage.png` - 合并后的预览图

### 2. Alpha Inheritance 的存储方式

在 Krita 5.x 中，Alpha Inheritance 通过 `channelflags` 属性存储：

```xml
<!-- Alpha Inheritance 启用 -->
<layer name="Paint Layer 82" channelflags="1110" ... />

<!-- Alpha Inheritance 未启用 -->
<layer name="Paint Layer 80" channelflags="" ... />
```

`channelflags="1110"` 是一个二进制标志：
- `1` - Red 通道继承
- `1` - Green 通道继承  
- `1` - Blue 通道继承
- `0` - Alpha 通道独立（即继承下层透明度）

> 注：早期版本可能使用 `inheritAlpha="1"` 属性，本工具同时支持两种格式。

### 3. PSD Clipping Mask

在 PSD 文件中，Clipping Mask 通过图层记录的 `clipping` 字段控制：
- `clipping = 0` - 普通图层
- `clipping = 1` - 剪贴到下方图层

### 4. 图层匹配策略

由于 Krita 导出 PSD 时可能会：
- 在图层名称末尾添加 null 字符 (`\x00`)
- 截断或修改组名称

本工具使用 **基于名称的匹配策略**：
1. 从 KRA 和 PSD 分别提取所有图层（扁平化处理）
2. 按图层名称匹配（去除 null 字符和空格）
3. 对于重名图层，按出现顺序依次匹配

### 5. 处理流程

```
┌─────────────┐     ┌──────────────────┐     ┌─────────────┐
│  input.kra  │────▶│  解析 maindoc.xml │────▶│ 图层列表     │
└─────────────┘     │  提取 channelflags│     │ + inherit_α │
                    └──────────────────┘     └──────┬──────┘
                                                    │
                    ┌──────────────────┐            │ 名称匹配
                    │   名称匹配        │◀───────────┘
                    │   设置 clipping   │
                    └────────┬─────────┘
                             │
┌─────────────┐     ┌────────▼─────────┐     ┌─────────────┐
│  input.psd  │────▶│  psd-tools 解析   │────▶│  修改后保存  │
└─────────────┘     └──────────────────┘     └─────────────┘
```

## 依赖库

- **psd-tools** - 用于读取和修改 PSD 文件
- **zipfile** (内置) - 用于解压 KRA 文件
- **xml.etree** (内置) - 用于解析 XML

## 限制

1. **图层名称依赖**：匹配依赖图层名称，如果 KRA 和 PSD 中图层名称不一致，可能无法正确匹配
2. **同名图层**：多个同名图层按出现顺序匹配，如果顺序不一致可能会错配
3. **psd-tools 写入限制**：复杂的 PSD 文件（智能对象、特殊效果等）可能无法正确保存

## 许可

MIT License
