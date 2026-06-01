import { useState } from 'react';
import { Input, Button } from 'antd';
import { SendOutlined } from '@ant-design/icons';

interface RequirementInputProps {
  onSubmit: (text: string) => void;
  disabled?: boolean;
}

export default function RequirementInput({ onSubmit, disabled }: RequirementInputProps) {
  const [text, setText] = useState('');

  const handle = () => {
    if (!text.trim()) return;
    onSubmit(text.trim());
    setText('');
  };

  return (
    <div style={{ marginBottom: 20 }}>
      <div style={{ marginBottom: 12, fontWeight: 600, fontSize: 15 }}>提交需求</div>
      <Input.TextArea
        rows={4}
        placeholder="请输入项目需求描述，例如：开发一个用户登录注册功能..."
        value={text}
        onChange={(e) => setText(e.target.value)}
        disabled={disabled}
        style={{ borderRadius: 12, marginBottom: 8 }}
      />
      <Button
        type="primary"
        icon={<SendOutlined />}
        onClick={handle}
        disabled={disabled || !text.trim()}
      >
        提交需求
      </Button>
    </div>
  );
}
