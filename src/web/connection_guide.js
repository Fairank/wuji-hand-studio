/* Presentation only. All choices, device ownership and control gates stay in the host views. */
(()=>{
 'use strict';
 const t=(zh,en)=>window.WujiLocale?.lang==='en'?en:zh;
 function selection({kind,canConnect,owner,firstGeneration,staleFeedback,interrupted,canDisconnect}){
  if(interrupted)return canDisconnect?
   t('反馈中断。结束反馈任务后，再重新连接。','Feedback interrupted. Close the feedback task before reconnecting.'):
   t('反馈任务尚未结束。请先核对停用状态。','The feedback task is still open. Verify the stop status.');
  if(staleFeedback)return t('反馈已过期。检查供电与连接，等候新数据。','Feedback is stale. Check power and the connection, then wait for new data.');
  if(owner||!canConnect||firstGeneration)return '';
  if(kind==='glove')return t('首次使用请先标定。已有手型档案可直接进入遥操作。','Calibrate first, or use an existing hand model for teleoperation.');
  if(kind==='hand')return t('按机身序列号核对设备，连接后查看反馈。','Check the serial number on the hand before connecting for feedback.');
  return '';
 }
 function teleoperation({phase,reason='',virtual,selected,startDisabled,blocked,target,canPrepare,followReady,confirmed}){
  const hint=reason=>({reason,calibrate:false});
  if(reason)return hint(reason);
  if(phase==='idle'){
   if(!selected)return hint(t('先选择手套，再核对映射型号与左右手。','Choose a glove, then check the mapping model and hand side.'));
   if(startDisabled)return {reason:blocked||t('暂时无法接入，请在连接详情中核对会话。','Connection is unavailable. Review the session in connection details.'),calibrate:true};
   return {calibrate:true,reason:virtual?
    t('用已标定的手型预览手套动作。','Preview glove motion with a calibrated hand model.'):
    t('先接入手套预览映射，再连接目标手。','Connect the glove for a mapping preview, then connect the target hand.')};
  }
  if(virtual)return hint('');
  if(phase==='preview'){
   if(!target)return hint(t('选择与映射型号和左右手一致的灵巧手。','Choose a hand matching the mapping model and side.'));
   if(canPrepare)return hint(t('核对目标手序列号，再连接查看反馈。','Check the hand serial number before connecting for feedback.'));
   return hint(t('请在连接详情中核对目标手和配对状态。','Review the target hand and pairing in connection details.'));
  }
  if(phase==='prepared'&&followReady)return hint(confirmed?
   t('点击“开始实机跟随”后，实体灵巧手将运动。','The physical hand will move when you start following.'):
   t('核对目标手，确认运动范围内没有障碍物。','Check the target hand and confirm its movement area is clear.'));
  return hint('');
 }
 window.WujiConnectionGuide=Object.freeze({selection,teleoperation});
})();
