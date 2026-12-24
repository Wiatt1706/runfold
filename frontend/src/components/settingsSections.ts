import type { ComponentType } from 'react'
import { Download, KeyRound, Sliders, Smartphone, Sparkles } from 'lucide-react'
import { t as tr } from '../locale'

export type SettingsSection = 'general' | 'network' | 'vault' | 'ai' | 'updates'

export const SECTIONS: { id: SettingsSection; label: string; keywords: string; icon: ComponentType<{ className?: string }> }[] = [
  { id: 'general', label: tr('常规与执行', 'General'), keywords: '环境 自检 开机自启 防火墙 热键 浏览器 cdp 并发', icon: Sliders },
  { id: 'ai', label: tr('AI 模型', 'AI models'), keywords: 'ai 大模型 openai deepseek gemini ollama 视觉 api key', icon: Sparkles },
  { id: 'vault', label: tr('变量与凭据', 'Variables and credentials'), keywords: '变量 密钥 secret 密码 加密 fernet', icon: KeyRound },
  { id: 'network', label: tr('远程与通知', 'Remote and notifications'), keywords: '手机 pin 4g 5g 穿透 tunnel token 域名 中继 bark 飞书 钉钉 推送 webhook', icon: Smartphone },
  { id: 'updates', label: tr('版本与更新', 'Updates'), keywords: '更新 升级 版本 下载 关于', icon: Download },
]
