import { useState } from 'react';
import { ArrowUpRightIcon } from '@phosphor-icons/react/dist/csr/ArrowUpRight';
import courtyard from '../../packages/demo/covers/art/sand-courtyard.webp';
import './housecut.css';

const perspectives = [
  {
    id: 'customers',
    en: [
      'Customers',
      'A quiet desk until dinner.',
      'Checkout is at noon. Your train leaves at five. Spend the afternoon working in the hotel courtyard.',
    ],
    zh: [
      '客户',
      '退房了，离发车还有五小时。',
      '中午退房，五点才发车。来酒店的庭院里，安安静静地把今天的工作做完。',
    ],
  },
  {
    id: 'investors',
    en: [
      'Investors',
      'Will it work at a second hotel?',
      'Eight of twelve guests booked again during our two-week trial. A second location would tell us whether that pattern holds.',
    ],
    zh: [
      '投资人',
      '换到第二家酒店，还能成功吗？',
      '在两周试点中，十二位客人里有八位再次预订。到另一家酒店试一次，才能知道这种需求是否稳定。',
    ],
  },
  {
    id: 'team',
    en: [
      'Team',
      'What to track on opening day.',
      'We know how many guests came back to the first courtyard. At the next site, record first visits separately from return visits.',
    ],
    zh: [
      '团队',
      '开业第一天，该记录什么？',
      '第一个庭院已有回访记录。第二个地点启用时，请把首次预订和回访分开记录。',
    ],
  },
];

export function housecutLink(language, audience) {
  const url = new URL(
    (import.meta.env.DEV && import.meta.env.VITE_HOUSECUT_URL) ||
      'https://skills.aaronguo.com/housecut',
  );
  if (language === 'zh') url.searchParams.set('lang', 'zh');
  if (audience) {
    url.searchParams.set('example', 'courtyard');
    url.searchParams.set('audience', audience);
  }
  return url.href;
}

export function Housecut({ language }) {
  const [picked, setPicked] = useState(perspectives[0]);
  const zh = language === 'zh';
  const [, title, body] = picked[language];
  return (
    <section
      className="hc-feature wrap"
      id="housecut"
      aria-label={zh ? '用 Housecut 讲故事' : 'Tell a story with Housecut'}
    >
      <div className="hc-about">
        <p className="eyebrow">HOUSECUT</p>
        <h2>
          {zh
            ? '同一个项目，三种讲法。'
            : 'One project. Three ways to tell it.'}
        </h2>
        <p>
          {zh
            ? '一家酒店把空闲的庭院用作共享办公室。换一位听众，看看同一次试点该怎么讲。'
            : 'A hotel turned an empty courtyard into a shared workspace. See how the story changes with the audience.'}
        </p>
        <p>
          {zh
            ? '把你的笔记整理成分镜，排练旁白，再把可编辑的工程交给同事。规划故事无需注册。'
            : 'Turn your own notes into scenes, rehearse the narration and pass an editable project to a teammate. No account needed to plan.'}
        </p>
        <a href={housecutLink(language)}>
          {zh ? '免费规划故事' : 'Plan a story free'}
          <ArrowUpRightIcon aria-hidden size={18} />
        </a>
      </div>
      <div className="hc-preview">
        <img src={courtyard} alt="" width="800" height="320" loading="lazy" />
        <div className="hc-preview-copy">
          <div
            role="group"
            aria-label={zh ? '切换受众' : 'Change the audience'}
          >
            {perspectives.map((item) => (
              <button
                key={item.id}
                aria-pressed={item.id === picked.id}
                onClick={() => setPicked(item)}
              >
                {item[language][0]}
              </button>
            ))}
          </div>
          <div aria-live="polite">
            <h3>{title}</h3>
            <p>{body}</p>
          </div>
          <div className="hc-example-link">
            <span>{zh ? '虚构案例' : 'Fictional example'}</span>
            <a href={housecutLink(language, picked.id)}>
              {zh ? '试试这个提纲' : 'Try this outline'}
              <ArrowUpRightIcon aria-hidden size={16} />
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}
